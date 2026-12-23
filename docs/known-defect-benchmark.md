# Known-defect acceptance benchmark

A passing generated test is not evidence that every business rule is covered. This
benchmark measures a small, explicit set of independently declared faults against one
unchanged generated suite. It runs in the Chromium CI job and archives the
`known-defect-benchmark` artifact for 14 days.

## Reference and oracle

The reference markup and OpenAPI document live in `tests/fixtures/known-defects`.
TestAtlas analyzes only those pristine files, generates source-backed proposals and
compiles three reviewed tests: a grouped Name/Email/Updates form journey, a Country
selection check and a profile JSON contract. The UI checks remain explicitly reviewed
assumptions; the API assertions come from the declared contract.

The independent fixture server in `tests/integration/known_defect_fixture.py` supplies
healthy behavior or injects a deliberate runtime fault. `cases.json` declares the
expected failing role and structured failure evidence. The generator never receives
the faulty markup/response or uses an observed failure to revise its expected test.
Every variant receives the same exported bundle, test IDs and plan checksum.

| Variant | Independent fault | Expected observable evidence |
| --- | --- | --- |
| Healthy | None | All three tests pass |
| API status | HTTP 500 replaces 200 | Actual status mismatch |
| API required field | `id` omitted | `$/id:missing` |
| API field type | Boolean `id` replaces integer | `$/id:expected_integer` |
| API parse | Malformed JSON | `$:invalid_json` |
| API enum | `state` outside its declared enum | `$/state:enum` |
| Form retention | Editing Email clears Name | Value assertion failure |
| Checkbox state | Editing Email unexpectedly opts into Updates | Checked-state assertion failure |
| Select retention | Country reverts to its placeholder | Value assertion failure |
| Known blind spot | Business total changes from 42 to 41, outside the reviewed contract | No generated assertion detects it |

An independent direct request verifies the healthy business total is 42 and the
blind-spot variant's total is 41. That extra oracle does not modify the generated
suite. The report deliberately includes this known miss: expected results are eight
detections among nine known faults, with all eight modeled faults detected, one
unasserted business fault missed and zero failures on the healthy three-test baseline.
These numbers describe this fixture only, not production defect recall or a coverage
percentage for arbitrary applications.

## Execution and evidence

The benchmark executes the platform-exported pytest/Playwright suite on a loopback
fixture server. It derives case status from JUnit, reconstructs the normal runner
manifest, and passes observations, JUnit, screenshots and traces through the existing
bounded `validate_evidence` path. Missing identities/artifacts, inconsistent statuses,
runner/collection errors or unexpected failures invalidate acceptance. Covered faults
must produce assertion failures and the declared status/path/UI-stage evidence; a
browser crash does not count as a caught defect. Form submissions are forbidden.

`benchmark-report.json` records source commit, reference hashes, plan/bundle hashes,
variant descriptions, outcomes, oracle agreement and artifact paths/sizes/checksums.
It reports healthy false failures, unexpected failures, modeled detections, the known
blind spot and the aggregate known-fault denominator separately. A partial run remains
`incomplete`; only a completed, matching run is `passed`. Thirty individual test
outcomes are expected across the ten variants. The CI pytest summary counts the
benchmark as one integration check; its child results are reported separately.

All archived application data is synthetic. The API fixture also carries a sentinel
value to check that raw response values do not enter structured observations, JUnit
or runner console output. This is a specific regression check, not a general promise
that screenshots/traces redact arbitrary application data.

This benchmark does not execute containers, create hosted execution records, release
worker locks or claim container cleanup. Its scope is explicit in the report. The
separate dedicated Docker fixtures exercise isolation and cleanup; installed-wheel
jobs check packaging. Broader application examples, real-host execution, provider-led
planning and additional business/workflow oracles remain release acceptance work.

## Run

Install the locked development environment and the same Playwright/Chromium tooling
used by browser CI, with Chromium sandbox support enabled on the test host. Then:

```sh
TESTATLAS_DASHBOARD_BROWSER=1 \
TESTATLAS_BENCHMARK_OUTPUT=/private/known-defect-results \
uv run --no-sync pytest tests/integration/test_known_defects_browser.py -q
```

Use a new output directory for each run. Reports and synthetic evidence remain in
that directory for review. Browser CI configures its disposable runner's namespace
support; this benchmark never disables Chromium's sandbox to bypass host limitations.
