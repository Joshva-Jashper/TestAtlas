# Automatic checkbox test discovery

Static HTML analysis and isolated browser inspection can draft native checkbox
journeys without a UI manifest or model call. Each draft remains an assumption
requiring review, with a pinned source line or private verified browser artifact.

The generated journey has five steps:

1. Assert unchecked state before changing the control.
2. Check it.
3. Assert checked state.
4. Uncheck it.
5. Assert unchecked state.

A passing journey requires two completed actions, three passed assertions and five
completed steps, plus the existing applicable evidence. This verifies local toggle
behavior; it does not establish a save, submission or business requirement. A failed
initial assertion stops before either action. The compiler accepts only this fixed
sequence for checkbox observations, even if a supplied flow/fact agrees on another
sequence. Review cannot replace it with arbitrary clicks or submissions.

## Eligible controls

The control must be a native checkbox with a unique label, aria-label or test ID.
Static discovery excludes a checked attribute, including `checked="false"`, as well
as required, disabled/readonly, hidden/inert, sensitive or ambiguous controls,
role/aria-checked overrides, dynamic attributes and inline event handlers. Radio
buttons and custom widgets remain outside this profile. Checkbox payload values
are not copied into the generated test.

Rendered discovery additionally checks current native checked and indeterminate
properties. It captures only unchecked, non-indeterminate, optional, visible and
enabled checkboxes. The inspector never checks/unchecks a control. It stores
`input_type: "checkbox"` and `initial_checked: false`, without its form value.
New inspections emit `live-dom-control-v3`; older v1 text and v2 text/select reports
remain readable and cannot carry checkbox observations. Text and select controls
cannot carry a checked-state field. Existing identity, size/digest and privacy
validation applies before any browser evidence is imported.

Static checkbox observations use `static-html-checkbox-v1` and identify their source
line as `line:N:checkbox`. Live observations use `live-dom-checkbox-v1` with the
existing owner-authenticated artifact URL. Both compile to the same reviewed
ordered program. False values survive saving, API responses and portable exports.

Oversized static journeys are excluded with an explicit normalized-flow budget
warning; other eligible fields can still be drafted. Browser imports keep the
existing fail-closed flow budget and do not save partial drafts.

Checkboxes share the existing ten-flow static budget and ten-control browser
budget with text fields and selects. The browser still scans at most 100 controls
on a page with at most 500; existing path, suite and execution limits remain.
Loading pages and executing reviewed actions can affect the application. Use an
authorized disposable test setup. A failure can leave state changed; this journey
is not a resource-cleanup or rollback guarantee. Evidence remains private and
screenshots/traces may contain application data.

## Verification

The API fixtures cover static analysis and imported v3 observations through review,
compilation, saved plans and export. Chromium fixtures verify static and rendered
controls, read-only inspection, excluded states/controls and completed toggle
counts. Offline Docker fixtures cover successful static toggles, a runtime-checked
control failing before mutation, and rendered discovery through reviewed execution
for public and request-only private repository plans.
