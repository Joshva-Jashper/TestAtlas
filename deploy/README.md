# TestAtlas {{VERSION}} — single-owner API bundle

Source commit: `{{SOURCE_COMMIT}}`.

This bundle contains the TestAtlas wheel, exported hash-locked runtime requirements,
manifest and standard-library verifier. Dependencies still require access to the
configured package index or an independently prepared trusted cache. This is not an
offline dependency wheelhouse, container image, database backup or production service
configuration. Python 3.12 and 3.13 are the tested runtime versions.

## Verify before installation

Obtain this bundle from the intended trusted GitHub Actions run. Confirm its source
commit in the run metadata. Checksums detect changed/mixed files; the included
manifest and verifier are not signatures or independent proof of authorship.
Do not execute a verifier from an untrusted download.

Extract into a new operator-controlled directory, then from that directory run:

```sh
python3.12 release.py verify --directory . --expected-source {{SOURCE_COMMIT}}
```

Keep the extracted five-file bundle unchanged. Do not put `.env`, virtual environments,
keys, databases or captures inside it. Verification refuses missing, changed or extra
files. `release.py unpack --archive BUNDLE.zip --destination NEW_DIRECTORY
--expected-source {{SOURCE_COMMIT}}` can verify and unpack another archive without
replacing an existing directory. All path ancestors must remain operator-controlled.

## Install into a new environment

Create a separate private release directory and virtual environment. The following
absolute paths are examples to replace with your own private locations:

```sh
python3.12 -m venv /private/testatlas/releases/{{SOURCE_COMMIT}}/venv
/private/testatlas/releases/{{SOURCE_COMMIT}}/venv/bin/python -m pip install --require-hashes -r requirements-runtime.txt
/private/testatlas/releases/{{SOURCE_COMMIT}}/venv/bin/python -m pip install --no-deps ./testatlas-*.whl
/private/testatlas/releases/{{SOURCE_COMMIT}}/venv/bin/python -m pip check
```

Do not install development extras, pytest, Ruff or Playwright into this API environment.
The dedicated application execution worker has separate runtime/image requirements.
This bundle does not provision Docker, pull application images or start workers.

## Private configuration and first start

Keep configuration and state outside both the bundle and environment. Use a private
configuration directory (mode 0700) and a `.env` file (0600) containing:

- `TESTATLAS_RUN_ACCESS_TOKEN`: a fresh private random value of at least 32 characters.
- `TESTATLAS_WORKSPACE_OWNER_ID`: the existing Supabase Auth owner UUID.
- Supabase project, publishable key, database host/password and TLS settings from [runtime setup](../docs/supabase-runtime.md).
- Optionally, a distinct `TESTATLAS_ARTIFACT_LINK_SECRET` to enable temporary links.

Do not commit these values, pass passwords in command arguments or copy production
credentials into a demo. Request-only GitHub/model keys remain user-provided in the
workspace; no default model key is required to start the API. Supabase PostgreSQL is required; local file storage is unsupported.

From the private configuration directory, start the installed API on loopback:

```sh
/private/testatlas/releases/{{SOURCE_COMMIT}}/venv/bin/python -m uvicorn testatlas.main:app --host 127.0.0.1 --port 8000
```

An explicitly configured first API start initializes its private store. Open
`http://127.0.0.1:8000/` and sign in as `testatlas` with the configured access token.
`/health/live` checks process liveness; owner-authenticated `/health/ready` observes
existing storage readability. Neither proves workload admission or write availability.
Keep the API without Docker-socket access; hosted execution is disabled by default.
Private/credentialed immediate execution requires the separately configured backend.
Before any non-loopback exposure, review TLS/proxy/authentication, private storage,
worker isolation and the independent deployment/security gates.

## Upgrade and rollback

Install into a new environment rather than upgrading the active one in place. Stop
all API and worker processes using the database. Create and verify a private snapshot
with the current version's backup CLI; keep the exact previous code/configuration
identity with it. Review schema compatibility before starting another code version.
Do not assume that the package version alone identifies compatible database state.

Rollback requires the matching earlier code/configuration and a reviewed compatible
snapshot restored to a new inactive database. Reconcile external resources, pending
jobs, retention/revocation decisions and rotate the evidence-link key before activation.
Do not start queue consumers until the operator has reviewed replay risks. This bundle
never changes the active environment/database, releases locks, replays jobs or tags a
release automatically. Follow the pinned [backup/recovery guide](https://github.com/Joshva-Jashper/TestAtlas/blob/{{SOURCE_COMMIT}}/docs/database-backup.md)
and [worker guide](https://github.com/Joshva-Jashper/TestAtlas/blob/{{SOURCE_COMMIT}}/docs/execution-worker.md).
