"""Conservative static HTML discovery; no scripts, rendering, reference reads or model calls."""

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from hashlib import sha256
from html.parser import HTMLParser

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
    "select",
    "option",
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
        if self.blocked:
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
        if self.stack[-1].tag == "textarea":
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


def discover_html_inputs(path, content):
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
        if any(
            _inside(child, label)
            and (child.tag == "img" or child.attrs.get("aria-label") or child.attrs.get("role"))
            for child in tree.nodes
        ):
            return None
        return _plain(label.text())

    names = {id(node): label_name(node) for node in tree.nodes}
    name_counts = Counter(name for name in names.values() if name)
    found, skipped = [], 0
    for node in tree.nodes:
        if node.tag not in {"input", "textarea"}:
            continue
        attrs = node.attrs
        kind = attrs.get("type", "text").lower() if node.tag == "input" else "text"
        if (
            node.blocked
            or kind not in _VALUES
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
        flow = UiFlow.model_validate(
            {
                "id": "auto-" + identifier,
                "title": f"Edit {locator['name'][:90]} (inferred)",
                "path": route,
                "actions": [{"action": "fill", "locator": locator, "value": _VALUES[kind]}],
                "assertions": [{"assertion": "value", "locator": locator, "value": _VALUES[kind]}],
            }
        )
        found.append((flow, node.line))
    omitted = max(0, len(found) - 10)
    warnings = [
        "Static HTML input behavior and served paths are assumptions; review before execution.",
        f"{skipped} controls excluded; {omitted} eligible controls omitted by the ten-flow budget.",
    ]
    if not found:
        warnings.append(
            "No supported static inputs found; JavaScript-rendered controls are not analyzed."
        )
    return tuple(found[:10]), tuple(warnings)


def _inside(node, parent):
    current = node.parent
    while current:
        if current is parent:
            return True
        current = current.parent
    return False


def observed_expectation(flow):
    return f"Assumption: UI input {flow.id} accepts and retains synthetic text."
