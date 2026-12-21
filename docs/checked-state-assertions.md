# Reviewed checked-state assertions

Declared UI contracts can verify a checkbox's checked state with a strict boolean:

```json
{
  "version": 1,
  "flows": [{
    "id": "agreement",
    "title": "Verify checkbox state",
    "path": "/preferences",
    "actions": [{"action": "check", "locator": {"by": "role", "role": "checkbox", "name": "Agree"}}],
    "assertions": [{"assertion": "checked", "locator": {"by": "role", "role": "checkbox", "name": "Agree"}, "checked": true}]
  }]
}
```

Use `checked: false` to assert unchecked state, usually after an `uncheck` action.
Both `check` and `uncheck` already exist. The new assertion verifies state explicitly;
a checkbox's HTML `value` string does not describe whether it is checked.

The `checked` field is required for this assertion and accepts only JSON booleans.
Strings such as `"false"`, numbers, null and lists are rejected. A checked assertion
cannot include `value` or credential references. Other assertion kinds cannot
include a non-null checked state. Older visible/text/value assertions serialize
as before, without an added checked field.

Exact accessible role/name, label and test-ID locators use the existing unique-match
rule. The platform-owned runner uses Playwright checked/unchecked expectations with
the existing bounded timeout. A state assertion counts only after it succeeds;
a failure retains the exact stage, such as `assertion:1:checked`, without claiming
a root cause. A successful action alone cannot satisfy a declared state assertion.
Screenshots/traces and execution-only credential restrictions remain unchanged.

## Intermediate checks in a journey

Use ordered steps to verify both states within one browser context:

```json
[
  {"action": "check", "locator": {"by": "label", "name": "Agree"}},
  {"assertion": "checked", "locator": {"by": "label", "name": "Agree"}, "checked": true},
  {"action": "uncheck", "locator": {"by": "label", "name": "Agree"}},
  {"assertion": "checked", "locator": {"by": "label", "name": "Agree"}, "checked": false}
]
```

Place this array in a flow's `steps`, omitting `actions` and `assertions`. The
example requires two completed actions, two passed assertions and four completed
steps. Failure labels use the ordered index, for example `step:4:checked`. Check
and uncheck are idempotent; these checks verify state at that moment. Add explicit
application assertions to verify persistence after saving or navigation.

Source analysis pins the complete declaration to the repository commit. Review,
compilation and portable exports preserve the boolean, including false. Changing
it changes the reviewed test definition for execution comparisons. Existing flow,
suite, time and artifact limits still apply. [Automatic checkbox discovery](automatic-checkbox-discovery.md) now drafts a bounded
reviewed toggle journey. Mixed/indeterminate-state assertions remain pending.

The real Chromium fixture covers both states, intermediate toggling, wrong expected
states, disabled controls, ambiguous locators and a non-checkbox target. The Docker
fixture verifies final unchecked state and a deliberate checked-state mismatch,
including assertion counts, failed stages, captures and container cleanup.
