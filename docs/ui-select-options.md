# Reviewed native dropdown selection

Declare `select_option` in a repository's `testatlas.ui.json` to choose an option
by its exact string value in a native HTML single-select control. Review and compile
the flow through the existing source-analysis workflow. This action is available
in both legacy action/assertion flows and ordered journeys; the separate [static discovery profile](automatic-ui-discovery.md) and
[live browser inspection](live-browser-discovery.md) can draft
simple dropdown choices without a manifest. Business expectations still require review.

```json
{
  "version": 1,
  "flows": [{
    "id": "country",
    "title": "Choose a country",
    "path": "/preferences",
    "actions": [
      {"action": "select_option", "locator": {"by": "role", "role": "combobox", "name": "Country"}, "value": "in"}
    ],
    "assertions": [
      {"assertion": "value", "locator": {"by": "label", "name": "Country"}, "value": "in"}
    ]
  }]
}
```

For `<option value="in">India</option>`, declare `"in"`. The displayed label is
not used as a fallback. The runner uses the value form of Playwright's
[select_option](https://playwright.dev/python/docs/input#select-options). An empty
string is allowed for an explicit placeholder option. Values remain synthetic
public data, bounded to 200 characters; credential references are rejected.

Exact accessible role/name (`combobox`), label and test-ID locators are supported.
Each action must resolve to exactly one element. Missing options, disabled
controls, ambiguous locators and non-select elements fail the action. A native
`multiple` attribute, including `multiple="false"`, is rejected before selecting.
Option-label/index selection, lists of values, forced interaction, custom scripts
and custom JavaScript dropdown widgets are outside this action's profile.

To check persistence across pages, use ordered `steps`: select the value, assert
the value, click the application's save/next button, assert the destination URL,
then assert the value on the destination control. See the
[journey guide](ui-interaction-tests.md#ordered-journeys-across-pages). Selecting
an option itself does not promise that the application saves it.

A selection counts as completed only after Playwright succeeds. A later value
assertion counts independently. Failures retain labels such as
`action:1:select_option`, `step:1:select_option` or `assertion:1:value`. A passing
result requires all reviewed actions/assertions, every ordered step, and the
existing applicable evidence. Screenshot/trace capture and credential restrictions,
same-origin isolation, source binding and execution budgets remain unchanged.

The Chromium export fixture verifies successful/empty/escaped values, missing and
disabled options, multiple controls, ambiguous locators, wrong element types, wrong
assertions and persistence through navigation. The Docker fixture includes a
selection plus value assertion in its existing direct and queued execution cases.
