# Reviewed UI interaction tests

TestAtlas can compile explicit UI contracts into Python Playwright/pytest tests, execute them in the
existing isolated browser runner, and show the exact failed action/assertion with screenshots and
traces. Declared workflows need a repository UI contract. Separately, [static HTML discovery](automatic-ui-discovery.md)
can draft simple field-edit assumptions without one. An [isolated browser inspection](live-browser-discovery.md) can additionally observe rendered
fields. No profile infers arbitrary JavaScript/React business workflows.

## Declare and review a flow

Add `testatlas.ui.json` to the repository and commit it. Use [the example](../examples/testatlas.ui.json)
as a starting point, adapting its path, controls and expectations to your application. It describes
filling a Name field with synthetic text, checking/unchecking Agree, clicking Save, and checking
visible text and the field value. The initial page must return HTTP 200 and have a visible body.

```json
{
  "version": 1,
  "flows": [{
    "id": "greeting",
    "title": "Greeting form",
    "path": "/",
    "actions": [
      {"action": "fill", "locator": {"by": "label", "name": "Name"}, "value": "Tester"},
      {"action": "click", "locator": {"by": "role", "role": "button", "name": "Save"}}
    ],
    "assertions": [
      {"assertion": "text", "locator": {"by": "test_id", "name": "message"}, "value": "Hello, Tester"}
    ]
  }]
}
```

Create a saved repository run and select **Analyze source at this commit**. Contract files are read
at that exact commit within the existing eight-file/24 KiB bounds. TestAtlas validates the entire UI
document before producing pinned flow facts/evidence and deterministic browser proposals. Optional
BYOK planning uses the same evidence and canonical expectation rules; provider/model choice is
unchanged. No model call is needed to generate the contract proposals, compile them or execute them.

Under **Compile reviewed tests**, select supported cases and review the complete normalized flow.
Confirm the paths, input values, assertions and interaction side effects. Create a new executable
contract run, then start execution or download the bundle. The original source plan is preserved;
revision checks reject stale selections. UI and API contract cases can coexist in one compiled run.

## Supported data and boundaries

- Locators: exact accessible role/name, exact label, or test ID. Roles: button, textbox, checkbox,
  link, heading, status and alert. Controls must match exactly one element; ambiguous matches fail.
- Actions: fill, click, check, uncheck. Only fill accepts a value. Password fields are rejected at
  runtime. Use synthetic public test data only; remembered credentials/authenticated flows are absent.
- Assertions: visible, text and value. Text/value use Playwright string expectations, including its
  standard text-whitespace normalization. Regexes, JavaScript, raw CSS/XPath and executable code are
  not accepted as locator/action programs. Literal strings remain data.
- Limits: ten flows/document; ten actions and ten assertions/flow; 3,500 bytes of normalized flow
  data; 120-character locator names; 200-character input/expectation values. Existing analysis,
  AI-context, suite size, wall-clock and artifact limits still apply. Large combined analyses can
  exceed the AI prompt limit even though deterministic compilation remains available.
- Starting paths are concrete same-origin ASCII paths without query strings, fragments, encoded
  characters or dot segments. Downloads and service workers are disabled for declared UI flows;
  browser routing aborts requests outside the initial origin. The dedicated offline network boundary
  remains the primary execution isolation control. Same-origin actions can change application state.

Known credential-like literals are rejected from UI contracts, but this is not a complete secret
scanner. Do not put secrets in flow data. Screenshots and traces can capture typed values and
application content; keep evidence private and review it before sharing. The same production tenant,
retention, deployment and independent sandbox-review gates remain outstanding.

## Results

Each UI observation records completed action count, passed assertion count and a failed-step label
such as `action:4:click`, `assertion:2:text`, or `navigation`. This identifies the failing step without
claiming its root cause. Initial HTTP status, body visibility, duration and error category remain
available. Passed flows require all declared actions/assertions to be reported complete, no failed
step, and screenshot/trace artifacts. Counts cannot turn an incomplete flow into a passed result.

Compilation and execution use the existing authenticated preview/compile/run routes; see the
[contract API guide](contract-tests.md). The generated runner interprets only this bounded data
schema through platform-owned Playwright calls. It never executes AI-generated Python or JS.

Still unsupported: inferred workflows, authentication/password inputs, uploads/downloads, arbitrary
navigation commands, custom scripts, drag/drop, multi-page/pop-up workflows and richer assertions.
