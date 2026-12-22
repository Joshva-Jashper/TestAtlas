"""Conservative static HTML discovery; no scripts, rendering, reference reads or model calls."""

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from hashlib import sha256
from html.parser import HTMLParser

from testatlas.domain.form_discovery import FormControl
from testatlas.domain.ui_flow import UiFlow

_VOID = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}
_LABELABLE = {"input", "textarea", "select", "button", "meter", "output", "progress"}
_IGNORED = {
    "script",
    "style",
    "template",
    "noscript",
    "svg",
    "iframe",
    "head",
    "title",
    "math",
    "object",
    "canvas",
    "audio",
    "video",
}
_VALUES = {
    "text": "TestAtlas sample",
    "search": "TestAtlas sample",
    "email": "qa@example.invalid",
    "tel": "5550100",
    "url": "https://example.invalid",
}
_SENSITIVE = re.compile(
    r"password|passwd|secret|token|api.?key|credit|card.?number|otp|one.?time|verification.?code",
    re.I,
)


@dataclass
class _Node:
    tag: str
    attrs: dict
    line: int
    parent: "_Node | None" = None
    blocked: bool = False
    children: list = field(default_factory=list)

    def text(self):
        if self.blocked or self.tag == "select":
            return ""
        return "".join(child if isinstance(child, str) else child.text() for child in self.children)


class _Html(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("root", {}, 1)
        self.stack = [self.root]
        self.nodes = []
        self.malformed = False

    def handle_starttag(self, tag, attrs):
        if len(self.nodes) >= 500 or len(self.stack) >= 40:
            raise ValueError("Static HTML node/depth limit exceeded.")
        if self.stack[-1].tag in {"textarea", "option"}:
            self.stack[-1].blocked = True
        attributes = {key: value or "" for key, value in attrs}
        style = re.sub(r"\s+", "", attributes.get("style", "").lower())
        dynamic = any(
            key.startswith((":", "@", "v-")) or "{" in value or "}" in value
            for key, value in attributes.items()
        )
        blocked = (
            self.stack[-1].blocked
            or tag in _IGNORED
            or len(attributes) != len(attrs)
            or dynamic
            or "hidden" in attributes
            or "inert" in attributes
            or attributes.get("aria-hidden", "").lower() == "true"
            or "display:none" in style
            or "visibility:hidden" in style
            or tag == "fieldset"
            and "disabled" in attributes
        )
        node = _Node(tag, attributes, self.getpos()[0], self.stack[-1], blocked)
        self.stack[-1].children.append(node)
        self.nodes.append(node)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in _VOID:
            return
        if len(self.stack) > 1 and self.stack[-1].tag == tag:
            self.stack.pop()
        else:
            self.malformed = True

    def handle_data(self, text):
        if not self.stack[-1].blocked:
            self.stack[-1].children.append(text)


def html_route(path):
    route = None
    if path == "index.html":
        route = "/"
    elif path.startswith("public/") and path.endswith(".html"):
        route = "/" + path.removeprefix("public/")
    elif "/" not in path and path.endswith(".html"):
        route = "/" + path
    if route is not None:
        try:
            return UiFlow.concrete_path(route)
        except ValueError:
            pass
    return None


def _plain(value):
    value = " ".join(value.split())
    return value if value and len(value) <= 120 and not any(c in value for c in "{}<>") else None


def _select_value(node):
    """Only explicit, bounded choices in a simple, initially empty native select."""
    if any(key in node.attrs for key in ("multiple", "size", "role")):
        return None
    options = [child for child in node.children if isinstance(child, _Node)]
    if (
        not 2 <= len(options) <= 20
        or any(child.tag != "option" or child.blocked for child in options)
        or any("value" not in child.attrs for child in options)
        or options[0].attrs["value"] != ""
        or "disabled" in options[0].attrs
        and "selected" not in options[0].attrs
        or any("selected" in child.attrs for child in options[1:])
    ):
        return None
    values = [child.attrs["value"] for child in options]
    if len(values) != len(set(values)):
        return None
    for option in options:
        value = option.attrs["value"]
        if (
            len(value) > 200
            or any(ord(c) < 32 or ord(c) == 127 for c in value)
            or _SENSITIVE.search(value + " " + option.text())
            or any(key.startswith("on") for key in option.attrs)
        ):
            return None
    return next(
        (
            option.attrs["value"]
            for option in options[1:]
            if option.attrs["value"].strip()
            and "disabled" not in option.attrs
            and option.attrs.get("aria-disabled", "").lower() != "true"
            and _plain(option.text())
        ),
        None,
    )


def discover_html_inputs(path, content):
    observations, notes = discover_html_tests(path, content)
    return tuple((flow, line) for flow, line, _ in observations), notes


def discover_html_tests(path, content):
    route = html_route(path)
    if route is None:
        return (), ("HTML route is unknown; no controls drafted.",)
    tree = _Html()
    try:
        tree.feed(content)
        tree.close()
    except (ValueError, RecursionError):
        return (), ("HTML exceeds the static parser profile; no controls drafted.",)
    if tree.malformed or len(tree.stack) != 1:
        return (), ("HTML is incomplete or has unsupported nesting; no controls drafted.",)
    # Styles can hide or rename apparent controls; they remain runtime assumptions.
    ids = Counter(node.attrs["id"] for node in tree.nodes if node.attrs.get("id"))
    test_ids = Counter(
        node.attrs["data-testid"] for node in tree.nodes if node.attrs.get("data-testid")
    )
    labels = [node for node in tree.nodes if node.tag == "label" and not node.blocked]

    def label_name(node):
        attrs = node.attrs
        if attrs.get("aria-labelledby"):
            return None
        if attrs.get("aria-label"):
            return _plain(attrs["aria-label"])
        if node.tag not in _LABELABLE:
            return None
        explicit = [
            label
            for label in labels
            if attrs.get("id") and ids[attrs["id"]] == 1 and label.attrs.get("for") == attrs["id"]
        ]
        if not explicit:
            parent = node.parent
            while parent and parent.tag != "label":
                parent = parent.parent
            if parent is not None and not parent.attrs.get("for"):
                descendants = [
                    item for item in tree.nodes if item.tag in _LABELABLE and _inside(item, parent)
                ]
                if len(descendants) == 1:
                    explicit = [parent]
        if len(explicit) != 1:
            return None
        label = explicit[0]
        if node.tag == "select" and _inside(node, label):
            return None  # Wrapped option text changes Playwright's exact label string.
        if any(
            _inside(child, label)
            and (child.tag == "img" or child.attrs.get("aria-label") or child.attrs.get("role"))
            for child in tree.nodes
        ):
            return None
        return _plain(label.text())

    names = {id(node): label_name(node) for node in tree.nodes}
    name_counts = Counter(name for name in names.values() if name)
    found, eligible, skipped, review_excluded = [], {}, 0, 0
    for node in tree.nodes:
        if node.tag not in {"input", "textarea", "select"}:
            continue
        attrs = node.attrs
        kind = attrs.get("type", "text").lower() if node.tag == "input" else "text"
        checking = kind == "checkbox"
        value = _select_value(node) if node.tag == "select" else _VALUES.get(kind)
        if (
            node.blocked
            or value is None
            and not checking
            or any(parent.tag in {"select", "option"} for parent in _parents(node))
            or kind not in _VALUES
            and not checking
            or checking
            and any(
                key in attrs
                for key in ("checked", "required", "role", "aria-checked", "indeterminate")
            )
            or any(
                key in attrs
                for key in (
                    "disabled",
                    "readonly",
                    "pattern",
                    "min",
                    "max",
                    "step",
                    "maxlength",
                    "minlength",
                )
            )
            or attrs.get("aria-disabled", "").lower() == "true"
            or attrs.get("aria-readonly", "").lower() == "true"
            or attrs.get("value")
            and not checking
            or attrs.get("aria-labelledby")
            or any(key.startswith("on") for key in attrs)
            or _SENSITIVE.search(
                " ".join(attrs.get(key, "") for key in ("name", "id", "aria-label", "autocomplete"))
            )
            or node.tag == "textarea"
            and node.text().strip()
        ):
            skipped += 1
            continue
        name = names[id(node)]
        if name and _SENSITIVE.search(name):
            skipped += 1
            continue
        test_id = _plain(attrs.get("data-testid", ""))
        if name and name_counts[name] == 1 and not _SENSITIVE.search(name):
            locator = {"by": "label", "name": name}
        elif test_id and test_ids[attrs["data-testid"]] == 1 and not _SENSITIVE.search(test_id):
            locator = {"by": "test_id", "name": test_id}
        else:
            skipped += 1
            continue
        identifier = sha256(
            (path + str(node.line) + json.dumps(locator, sort_keys=True)).encode()
        ).hexdigest()[:24]
        verb = "Choose" if node.tag == "select" else "Edit"
        try:
            flow = (
                checkbox_flow(
                    "auto-" + identifier,
                    f"Toggle {locator['name'][:90]} (inferred)",
                    route,
                    locator,
                )
                if checking
                else UiFlow.model_validate(
                    {
                        "id": "auto-" + identifier,
                        "title": f"{verb} {locator['name'][:90]} (inferred)",
                        "path": route,
                        "actions": [
                            {
                                "action": "select_option" if node.tag == "select" else "fill",
                                "locator": locator,
                                "value": value,
                            }
                        ],
                        "assertions": [{"assertion": "value", "locator": locator, "value": value}],
                    }
                )
            )
        except ValueError:
            skipped += 1
            review_excluded += 1
            continue
        found.append((flow, node.line, None))
        eligible[id(node)] = flow
    grouped, forms_skipped = [], 0
    for index, form in enumerate(node for node in tree.nodes if node.tag == "form"):
        controls = [
            node
            for node in tree.nodes
            if node.tag in {"input", "textarea", "select"} and _inside(node, form)
        ]
        if (
            form.blocked
            or not 2 <= len(controls) <= 3
            or any(parent.tag == "form" for parent in _parents(form))
            or any(node.tag == "form" and _inside(node, form) for node in tree.nodes)
            or any(id(node) not in eligible or "form" in node.attrs for node in controls)
            or form.attrs.get("id")
            and ids[form.attrs["id"]] != 1
            or form.attrs.get("id")
            and any(node.attrs.get("form") == form.attrs["id"] for node in tree.nodes)
        ):
            forms_skipped += 1
            continue
        members = []
        for node in controls:
            flow = eligible[id(node)]
            if flow.steps:
                members.append(FormControl(kind="checkbox", locator=flow.steps[0].locator))
            else:
                action = flow.actions[0]
                members.append(
                    FormControl(kind=action.action, locator=action.locator, value=action.value)
                )
        identifier = sha256(
            (
                path
                + str(form.line)
                + json.dumps([member.model_dump(mode="json") for member in members], sort_keys=True)
            ).encode()
        ).hexdigest()[:24]
        try:
            flow = form_journey(
                "auto-form-" + identifier, f"Edit form {index + 1} (inferred)", route, members
            )
        except ValueError:
            forms_skipped += 1
            continue
        grouped.append((flow, form.line, tuple(members)))
    omitted = len(found) - min(len(found), max(0, 10 - len(grouped)))
    warnings = [
        "Static HTML input behavior and served paths are assumptions; review before execution.",
        f"{skipped} controls excluded; {omitted} eligible controls omitted by the ten-flow budget.",
    ]
    if grouped or forms_skipped:
        warnings.append(
            f"{len(grouped)} form journeys drafted; {forms_skipped} forms excluded; "
            f"{max(0, len(grouped) - 10)} form journeys omitted by the shared ten-flow budget."
        )
    if review_excluded:
        warnings.append(
            f"{review_excluded} controls excluded by the normalized-flow budget/profile."
        )
    if not found and not grouped:
        warnings.append(
            "No supported static inputs found; JavaScript-rendered controls are not analyzed."
        )
    return tuple((grouped + found)[:10]), tuple(warnings)


def _inside(node, parent):
    current = node.parent
    while current:
        if current is parent:
            return True
        current = current.parent
    return False


def _parents(node):
    current = node.parent
    while current:
        yield current
        current = current.parent


def observation_profile(flow):
    if flow.steps and any(getattr(step, "action", None) == "check" for step in flow.steps):
        return "static-html-checkbox-v1"
    return (
        "static-html-select-v1"
        if flow.actions and flow.actions[0].action == "select_option"
        else "static-html-input-v1"
    )


def observed_expectation(flow, profile=None):
    if profile in {"static-html-form-v1", "live-dom-form-v1"}:
        return (
            f"Assumption: UI form {flow.id} retains reviewed values through a bounded edit journey."
        )
    if observation_profile(flow) == "static-html-checkbox-v1":
        return (
            f"Assumption: UI checkbox {flow.id} starts unchecked "
            "and supports checked/unchecked states."
        )
    if observation_profile(flow) == "static-html-select-v1":
        return f"Assumption: UI choice {flow.id} accepts and retains a reviewed option value."
    return f"Assumption: UI input {flow.id} accepts and retains synthetic text."


def checkbox_flow(identifier, title, path, locator):
    """Canonical reviewed toggle program shared by static and live observations."""
    return UiFlow.model_validate(
        {
            "id": identifier,
            "title": title,
            "path": path,
            "steps": [
                {"assertion": "checked", "locator": locator, "checked": False},
                {"action": "check", "locator": locator},
                {"assertion": "checked", "locator": locator, "checked": True},
                {"action": "uncheck", "locator": locator},
                {"assertion": "checked", "locator": locator, "checked": False},
            ],
        }
    )


def form_journey(identifier, title, path, controls):
    """Edit each observed member, verify it, then recheck every final value/state."""
    if not isinstance(controls, (tuple, list)) or not 2 <= len(controls) <= 3:
        raise ValueError("Form journeys require two or three controls.")
    members = [
        item if isinstance(item, FormControl) else FormControl.model_validate(item)
        for item in controls
    ]
    locators = [member.locator.model_dump_json() for member in members]
    if len(locators) != len(set(locators)):
        raise ValueError("Form control locators must be distinct.")
    steps, final_checks = [], []
    for index, member in enumerate(members):
        locator = member.locator.model_dump()
        if member.kind == "checkbox":
            program = checkbox_flow(f"member-{index}", "Reviewed field", path, locator).steps
        else:
            program = [
                {"action": member.kind, "locator": locator, "value": member.value},
                {"assertion": "value", "locator": locator, "value": member.value},
            ]
        steps.extend(program)
        final_checks.append(program[-1])
    return UiFlow(id=identifier, title=title, path=path, steps=steps + final_checks)
