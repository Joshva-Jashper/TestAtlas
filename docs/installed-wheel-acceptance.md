# Installed-wheel acceptance

CI now checks the built package separately from the editable development checkout.
The `Installed wheel` jobs run on Python 3.12 and 3.13, the versions covered by the
current `>=3.12,<3.14` package declaration. Each job:

1. Builds a wheel and exports runtime dependencies from `uv.lock`, without the project
   or development extras in the requirements file.
2. Creates a separate virtual environment, installs those dependencies with their
   locked hashes, installs the wheel without dependency re-resolution, and runs
   `uv pip check`.
3. Invokes `tests/acceptance/installed_wheel.py` with Python's `-I` isolated mode from
   outside the checkout. The probe requires a virtual environment, imports from its
   site-packages, compares every installed package file with the selected wheel and
   rejects environments containing pytest, Playwright or Ruff.
4. Starts the actual `testatlas.main:app` Uvicorn entry point on loopback, checks
   liveness, owner authentication, the empty dashboard and keyboard skip target, authenticated workspace
   diagnostics, saved-run pagination, the evidence storage page and JavaScript assets,
   then makes its synthetic database unavailable to verify private readiness `503`,
   independent liveness and no storage recreation, and shuts the process down.
5. Uses bounded, controlled GitHub metadata through the installed app factory to
   verify pinned Vite setup inference, UI/API source proposals, reviewed compilation,
   bundle identity and exported Python syntax. No GitHub credentials or AI keys are
   used. No repository code or exported test code is executed by this probe.
6. Waits for preflight/execution terminal status and verifies explicit unconfigured-
   worker blockers, matching attempt identities, confirmed cleanup and zero verified
   outcomes. It checks the saved dashboard and exact-attempt evidence inventory,
   then the installed backup CLI's create,
   verify and restore operations, then reopens the restored plan and blocked attempt
   with owner authentication. A separate packaged worker-inspector invocation
   verifies a bounded missing-configuration blocker without Docker or a job.

The source metadata is a synthetic fixture, not a running repository application.
This job does **not** execute application containers or test assertions against an
application. The independent Chromium and dedicated Docker jobs continue to exercise
those paths. A green installed-wheel report establishes package/runtime acceptance;
it does not close the full clean-host worker/cache/security-profile, production
sandbox review, known-defect efficacy or deployment/recovery acceptance gates.

## Archived evidence

The separate [packaged container probe](packaged-container-acceptance.md) now runs
real queued UI/API execution from a fresh wheel on the prepared Docker fixture host,
including evidence downloads and API restart. Its scope and artifact are separate
from the runtime-only reports described here.

Each Python job archives the wheel, locked runtime requirements and
`installed-wheel-report.json` for 14 days in the workflow's
`installed-wheel-python-VERSION` artifact. The JSON records Python/package version,
source commit, wheel SHA-256, installed file count, passed check names and a final
status. It explicitly labels controlled metadata and container execution as outside
this probe. Failures report a fixed check name and exception type, without row data,
operator configuration or captured application evidence. Missing reports or failed
installation steps are workflow failures, never passing acceptance results.

Use the report and wheel from the same job/commit when reviewing a release candidate.
These artifacts are CI evidence, not published releases or production backups.

## Run locally on Linux

Use a fresh environment and an output directory outside the repository. Build/export
from the checkout, then run the probe with the new environment's Python:

```sh
uv build --python 3.12 --wheel --out-dir /tmp/testatlas-wheel
uv export --locked --no-dev --no-emit-project --format requirements.txt > /tmp/testatlas-runtime.txt
uv venv --python 3.12 /tmp/testatlas-runtime
uv pip install --python /tmp/testatlas-runtime/bin/python --require-hashes -r /tmp/testatlas-runtime.txt
uv pip install --python /tmp/testatlas-runtime/bin/python --no-deps /tmp/testatlas-wheel/*.whl
uv pip check --python /tmp/testatlas-runtime/bin/python
/tmp/testatlas-runtime/bin/python -I tests/acceptance/installed_wheel.py \
  --wheel /tmp/testatlas-wheel/testatlas-0.1.0-py3-none-any.whl \
  --output /tmp/testatlas-installed-wheel-report.json
```

Use an empty wheel output directory so the glob selects one wheel, and adjust its
filename when the package version changes. Repeat with Python 3.13. CI supplies the
exact checkout commit through `--source-commit`; local runs default to
`local_unrecorded` unless you supply that identity yourself. The probe strips inherited
`TESTATLAS_*` settings, uses a temporary working directory and synthetic owner access,
and does not read an operator `.env`. Generated databases are temporary and the
report contains only acceptance metadata. It is a test harness, not an installer,
worker launcher or recovery approval command.

## Deployable candidate bundle

Each job now builds and verifies a [release bundle](release-bundles.md), unpacks it
to a new private directory and installs its hash-locked requirements and exact wheel.
The isolated acceptance probe invokes the copied standalone verifier and binds the
installed distribution metadata and source/proof identity to that bundle. The ZIP
is included in the same fourteen-day artifact. It is an API deployment candidate,
not an automatic release, database backup or offline dependency wheelhouse.
