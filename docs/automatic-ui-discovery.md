# Automatic static HTML control discovery

TestAtlas can now draft small UI interaction tests without a `testatlas.ui.json` manifest. Analyze a
saved run's source, review the inferred cases, then compile and execute them through the existing
Python Playwright/pytest runner or download their bundle.

This initial discovery profile reads **static HTML source**. It does not render a browser, execute
JavaScript, understand React/JSX, infer business workflows, or click submit/payment/delete controls.
A JavaScript-only entry page with an empty app root honestly produces no supported input drafts.
Explicit [UI contracts](ui-interaction-tests.md) still support richer declared workflows.

## What is generated

For a supported editable input/textarea with a unique associated label, `aria-label`, or test ID,
TestAtlas drafts one flow: fill a fixed synthetic public value, then verify that the field retains it.
Text/search fields and textareas use `TestAtlas sample`; email, telephone and URL fields use
`qa@example.invalid`, `5550100`, and `https://example.invalid`. Existing field values are never copied
into generated steps. Each draft includes source lines, pinned file URL/content digest, inferred
path, a low-confidence observation and an explicit **assumption** expectation.

Native single-select dropdowns can also draft one `select_option` action and one
matching value assertion, without a manifest. The new `static-html-select-v1`
observation uses the first eligible, enabled nonempty option value from source.
Unlike text-field samples, this value is copied from the reviewed source choices;
it is not an invented synthetic value. The draft proves no save or business outcome.
Its title says **Choose**, its source location identifies the select, and its
expectation remains an assumption through review, export and execution.

Dropdown locators require an explicit `aria-label`, a separate label associated
with `for`, or a unique test ID. Wrapped labels include option text in Playwright
label matching and are not inferred; a unique test ID can still identify that select.

Dropdown discovery requires an initially empty first placeholder option followed by
at least one eligible choice. All two to twenty direct options must have explicit,
unique values; values are at most 200 characters and cannot contain control
characters. Multiple/size/role overrides, optgroups, nested markup, dynamic options,
non-placeholder selected defaults, sensitive option values/text, inline handlers
and ambiguous controls are excluded. Disabled choices are skipped. No submission
or navigation is inferred. Explicit contracts can describe choices outside this
conservative discovery profile. The separate [live browser profile](live-browser-discovery.md) can now observe
simple JavaScript-rendered native choices, also requiring review.

Served paths are conventions requiring review: root `index.html` maps to `/`, another root `.html`
file maps to its filename path, and `public/...html` maps to the same path without `public/`.
Other template paths are not mapped. No static path convention proves the app's actual routing.

The dashboard shows the generated flow and its assumption basis before review. Compilation creates
a new immutable `interaction` run, keeping the original run and evidence intact. API/declared UI
contract checks can be selected with inferred cases; each test keeps its own expectation basis.
Inferred behavior cannot be relabeled as a documented contract or changed to arbitrary actions during
compilation. The proposal must exactly match its included observation and evidence.

Optional initially unchecked native checkboxes also draft a reviewed five-step
[state/toggle journey](automatic-checkbox-discovery.md). They share the text/select
budget, exclude required/prechecked/custom controls, and do not copy checkbox values.

Forms with two or three fully eligible controls can also produce a
[grouped edit-and-retention journey](static-form-journeys.md), prioritized within
the same ten-draft budget. Each field is verified after editing and rechecked at
the end. These drafts do not submit the form.

## Conservative exclusions and limits

The parser skips unsupported/sensitive types, password/token/card-like fields, hidden or inert
sections, disabled/readonly fields, known constraints and inline event handlers, prefilled values,
ambiguous/duplicate locators, and dynamic/template-like attributes. Script, style, template, iframe
and other unsupported embedded contexts are not inspected as controls. Malformed/incomplete nesting
or parser budgets produce a warning instead of partial inferred flows. Missing labels can fall back
to a unique test ID, but there is no raw CSS/XPath fallback.

Text and dropdown drafts share the same limit of ten inferred flows per file. Warnings report excluded and budget-omitted controls,
and tell users when no supported static inputs were found. The existing source limits (eight files,
24 KiB each), analysis/module/fact limits, model context cap, 25-test hosted suite cap and runner
resource/artifact limits still apply. The HTML parser caps elements at 500 and nesting at 39 levels.
Known credential-like label patterns are omitted; this is not a complete secret scanner.

A valid-looking static input may be hidden by stylesheets, replaced by scripts, dynamically masked,
or served at a different URL. Those are reasons to review and interpret a failure carefully. A failed
synthetic fill is an observed mismatch with an assumption, **not proof of an application defect**.

No live provider is required. Optional user-selected BYOK planning receives bounded source evidence,
uses the same citation rules, and cannot bypass the compiler's fixed inferred flow. Keys stay in the
trusted service and never enter the test container. Existing same-origin routing, screenshot/trace
privacy, cancellation and cleanup controls remain in force.

An additional [isolated live browser profile](live-browser-discovery.md) now observes supported
JavaScript-rendered inputs. Reliable route resolution, multi-step workflow inference and expected
business outcomes grounded in requirements remain outstanding.
