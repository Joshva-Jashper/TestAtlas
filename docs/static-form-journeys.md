# Reviewed static form journeys

Source analysis can group two or three eligible controls inside one static HTML
`form`, without a UI manifest or model call. Analyze a saved repository run, review
the form draft, then compile it for isolated execution or portable export.

A grouped journey edits each field and checks its result in DOM order. Native
checkboxes use their guarded check/verify/uncheck/verify program. After those
programs finish, the journey rechecks every final value/state. This can detect a
later field edit resetting an earlier one, which independent field tests may miss.

For Name, Email and an optional Updates checkbox, the generated journey has four
actions and eight assertions over twelve steps. A failure at `step:10:value` means
the final Name value check failed after the individual edits completed. The stage
identifies the observed failure; the expectation remains an **assumption**, not a
confirmed business requirement or application defect.

## Supported profile and review

- Two or three input/textarea/select controls must all be eligible for the existing
  static text, native single-select or optional-checkbox profiles. Unsupported,
  sensitive, prefilled, disabled or ambiguous members exclude the whole form draft;
  eligible independent field drafts remain available.
- Controls need globally unique exact labels or test IDs. Nested forms, duplicate
  form IDs and explicit/external `form` associations are excluded.
- Buttons are ignored. Generated programs contain no click, navigation or submission
  action. Editing can still trigger application handlers; use a disposable test setup.
- Journeys obey the existing ten-action/ten-assertion, 25-step and 3,500-byte flow
  limits. Some three-checkbox combinations exceed those bounds and are excluded.
- Grouped journeys are prioritized within the same ten-draft-per-file limit as
  individual controls. Warnings report excluded forms and omitted field/form drafts.
  Review can select grouped journeys, individual tests or both; these are distinct
  tests, not a guarantee of complete or independent behavioral coverage.

Static served paths still follow the existing filename conventions and need review.
The parser does not infer validation rules, save outcomes or business workflows.
The [rendered browser profile](rendered-form-journeys.md) now supports complete
native form groups as well. Automatic submission workflows remain follow-up work.

## Evidence, compilation and execution

`static-html-form-v1` evidence records compact typed control descriptions and a
commit-pinned form source location. The compiler rebuilds the platform-owned
journey from those descriptions and compares it with the reviewed fact. Unknown
program fields, arbitrary actions/credentials, changed values/paths and mismatched
source locations fail compilation. The fragment does not carry executable code.

Same-line controls and forms have distinct evidence references, so minified HTML
can be analyzed without identifier conflicts. Existing single-field references
remain unchanged where no conflict exists.

Each field is asserted after editing and again at the end; all declared checks
must finish before a pass is accepted. Existing step/action/assertion counts,
failure explanations, screenshots/traces, private artifact access and execution
limits apply. A failed journey stops at its failing step and does not promise a
rollback of application state.

The real Chromium and offline Docker fixtures use a controlled form with a Save
button and a route where editing Email clears Name. They verify a passing form,
the final-retention failure, exact completion counts, captures and cleanup. The
browser fixture additionally checks that no submit request occurred.
