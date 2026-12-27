# Verified API release bundles

Each installed-wheel CI job now assembles `testatlas-release.zip` and installs the
runtime environment from its verified unpacked files. Retrieve it from the
`installed-wheel-python-3.12` or `installed-wheel-python-3.13` artifact for the
intended source commit. Artifacts are retained for fourteen days. For deployment,
use a reviewed merged-main run; a PR artifact is a test candidate, not a release.
Nothing automatically tags, publishes, installs or activates a release.

## Contents and verification

The ZIP contains exactly five flat regular files:

- The universal TestAtlas wheel built from that checkout.
- `requirements-runtime.txt`, exported with hashes from `uv.lock` without dev extras.
- `release.json`, recording package/version/Python metadata, full source commit and
  the exact size/SHA-256 of every payload file.
- `release.py`, a standalone standard-library verifier/unpacker.
- `README.md`, with revision-pinned installation, configuration, startup and recovery guidance.

The archive contains no database, configuration directory, captures, credentials,
container image or dependency wheelhouse. Review the explicit builder inputs; this
is not a credential scanner. Runtime dependencies still need a trusted package index
or independently prepared cache. The dedicated worker/cache/security-profile setup
remains separate from the API environment.

Use a trusted GitHub artifact/run and compare its full source commit with operational
records. Checksums and the declared commit detect changed or mixed files; neither
the manifest nor its bundled verifier independently authenticates the author. Do not
execute a verifier obtained from an untrusted source. The `authorship_verified`
result intentionally remains false.

To build a candidate from a reviewed checkout:

```sh
uv build --wheel --out-dir dist
uv export --locked --no-dev --no-emit-project --format requirements.txt > runtime-requirements.txt
python tools/release_bundle.py build --wheel dist/testatlas-0.1.0-py3-none-any.whl \
  --requirements runtime-requirements.txt --readme deploy/README.md \
  --source-commit FULL_REVIEWED_COMMIT --output testatlas-release.zip
python tools/release_bundle.py verify --archive testatlas-release.zip \
  --expected-source FULL_REVIEWED_COMMIT
python tools/release_bundle.py unpack --archive testatlas-release.zip \
  --destination NEW_PRIVATE_DIRECTORY --expected-source FULL_REVIEWED_COMMIT
```

Keep generated bundles/requirements outside the repository or under an ignored build
directory. Output parents must already exist under operator control. Existing output
files/directories, final-component symlinks, unknown/duplicate/archive traversal
entries and byte/revision mismatches are refused. Unpack validates all bytes before
creating its new 0700 directory and 0600 files. It removes its own partial outputs on
normal failures; interrupted or failed filesystem cleanup still requires operator
review. It never overwrites an existing environment or repairs a database.

Input files are bounded at 32 MiB, outer archives and aggregate archive contents at
64 MiB, and manifests at 64 KiB. Requirements/README/verifier builder inputs have
smaller limits. Fixed ZIP timestamps, ordering and file modes make builds repeatable
for identical inputs with the same builder. This is not a claim of independently
reproducible compilation across toolchain versions. Directory verification requires
the five-file bundle to remain unchanged; keep configuration/state/environments elsewhere.

## Installation and operational scope

The bundled README installs into a new Python 3.12/3.13 environment using hash-required
runtime dependencies and the exact verified wheel, then runs package consistency
checks. Configuration/state remain private and separate. Start the API on loopback,
check public liveness and owner-only storage readiness, and use the existing reviewed
worker/backup/recovery procedures. The API environment receives no Docker socket.

Before an upgrade/rollback, stop every API/worker using the store, save a verified
snapshot with the matching code/configuration identity and review schema compatibility.
Do not infer compatibility from a reused package version. Activation, external resource
reconciliation, queued-job replay review, retention/revocation and link-key rotation
remain explicit operator actions. Schema changes use reviewed Supabase migrations; PostgreSQL
is the only application persistence backend. Apply reviewed schema migrations before startup.

Unit checks cover byte/revision binding, standalone verification, repeatable archives,
unsafe entries, private/no-replace extraction and failed extraction cleanup. Both
fresh-wheel CI jobs install the verified bundle's files, invoke its standalone verifier
under isolated Python and bind installed package metadata/provenance to the bundle.
The broader browser and dedicated Docker/recovery checks continue independently.
This narrows API packaging/deployment handoff; clean-host worker setup and independent
production deployment/security acceptance remain open.

Before a release decision, use the [candidate reviewer](release-candidate-review.md)
to bind the verified bundles to the same-revision browser, known-defect, container and
recovery evidence. The resulting index keeps independent operational/security review
and release authorization pending.
