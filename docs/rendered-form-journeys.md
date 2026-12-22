# Reviewed rendered form journeys

Isolated browser inspection can now identify complete two- or three-field native
forms after JavaScript renders them. The existing dashboard flow discovers controls,
imports verified browser evidence, presents form drafts for review, then compiles
an immutable interaction run for execution or export. No UI manifest or model key
is required.

The journey edits and verifies every member in order, then rechecks all final
values/states. It uses the same bounded program as [static form discovery](static-form-journeys.md).
Checkboxes retain their unchecked-state guard and check/verify/uncheck/verify
sequence. A Name/Email/optional-checkbox form has four actions, eight assertions
and twelve steps. This can catch a later edit resetting an earlier field.

These remain reviewed **assumptions**. Inspection does not fill, toggle or submit;
the subsequent reviewed test performs the edits. No button click, navigation or
submission is generated. Loading a page and editing fields can still trigger
application handlers; use an authorized disposable setup.

## Complete membership and snapshot boundaries

After collecting up to ten eligible controls, the inspector checks their native
form owners together using retained element handles. It verifies that all two or
three native fields of an owner are exactly those captured nodes in native order,
that they remain eligible, and that their observed descriptions still match.
Nested forms, explicit/external form associations and incomplete forms are excluded.
Unsupported hidden/password/disabled members prevent a form group; eligible
individual fields remain available. Unknown custom form-associated widgets and
owners above the bounded associated-element profile are excluded.

The inspector does not infer group membership from label text, guessed selectors
or framework names. A moving/invalid form snapshot can yield no groups while
preserving individual observations. Temporary handles are disposed after capture.
This is a bounded snapshot, not a hydration-completion, stable-DOM or full-coverage
guarantee. Frames, authenticated state and broader custom controls retain the
existing discovery limitations.

## Report, review and evidence

New reports use `live-dom-control-v4` and add `forms`, a bounded list of ordered
`control_indices` referring to captured controls. References must be distinct,
in range and disjoint across groups. There are at most five groups over ten
controls. No form names, action URLs, hidden/current values or HTML are added to
this metadata. Existing bounded option-value and unchecked-checkbox metadata rules
remain unchanged. Older v1–v3 reports remain readable and cannot carry form groups.

Imported `live-dom-form-v1` observations contain compact typed control descriptions
and a private verified artifact reference. The compiler reconstructs the canonical
journey, checks its path/index/location binding and rejects changed program data or
unknown fields. Artifact identity, digest/size and report counts are verified before
import. All final checks must complete before a pass is accepted.

Grouped journeys are prioritized within the shared ten-draft-per-page budget;
individual controls are not duplicated inside the report. Import notes distinguish
captured controls from omitted drafts. Over-budget groups are excluded with a note;
individual drafts retain their own existing validation/flow limits. Existing
source/run history and compiled plans remain immutable.

Screenshots/traces remain private and may contain application data excluded from
the structured report. Normal cancellation, credentials, evidence limits, retention
and sandbox policies apply. Passing these fixtures does not satisfy the independent
production sandbox-review gate.

## Verification

Unit/API checks cover v4/legacy reports, invalid and overlapping membership,
review/export, budgets, exact artifact provenance and private-plan propagation.
The real browser fixture renders a valid form plus an incomplete hidden-field
form, confirms read-only inspection, selects only the valid form drafts and checks
both retention and a deliberate cross-field reset without submission.
Public/private offline Docker fixtures repeat inspection, verified evidence import,
reviewed compilation, fresh execution and container cleanup. A retention mismatch
is recorded at `step:10:value` with four completed actions, five passed assertions
and nine completed steps; it remains an observation rather than a confirmed cause.
