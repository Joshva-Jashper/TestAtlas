# Clean-host acceptance for the supported demo

Use this runbook on a newly prepared supported Linux host with a reviewed release
revision. Completing CI is a prerequisite, not evidence that this host is ready.
This document does not provision a host, start services or authorize public execution.
Record each gate as **passed**, **blocked** or **not tested**. Leave the overall
acceptance blocked until every required gate has been reviewed.

## 1. Establish the candidate and private workspace

Choose one full source SHA and record the trusted workflow run IDs, bundle SHA-256,
Python version, OS/kernel and operator review date. Use successful push artifacts
from that revision; PR merge-checkout artifacts may have a different source SHA.
Follow [candidate evidence review](release-candidate-review.md) to verify matching
browser, package, benchmark and Docker evidence. Keep the known benchmark miss visible.

Create operator-owned private directories for configuration, release environments,
state, backups and acceptance evidence. Keep configuration/state outside the verified
bundle and checkout. Use synthetic demo data and disposable, explicitly authorized
repositories. Do not copy production credentials or store request-only keys in notes.

## 2. Install and start the API

Follow the revision-pinned README inside the [verified release bundle](release-bundles.md):
verify its expected source, install hash-locked requirements and the wheel into a
fresh Python 3.12 or 3.13 environment, then run `pip check`. Record command exit
statuses and the selected package identity. Do not install development extras into
the API environment.

Configure the private owner token, existing Auth owner UUID and Supabase connection settings as described in [runtime setup](supabase-runtime.md). Start on loopback without
Docker-socket access. Check:

| Observation | Required result |
| --- | --- |
| `/health/live` | Process responds successfully |
| `/health/ready` without owner login | Authentication required |
| `/health/ready` with owner login | Existing storage readable |
| Saved workspace without owner login | Authentication required |
| Workspace after login | Loads without exposing configuration secrets |
| API restart | Saved plans remain accessible |

Readiness does not prove write capacity or worker readiness. Use the normal
synthetic plan/save workflow below to exercise writes. Stop if authentication,
permissions, persistence or package identity differs from the reviewed setup.

## 3. Prepare the dedicated worker

Follow [execution-worker configuration](execution-worker.md#dedicated-worker-configuration)
and [queue setup](execution-queue.md). API and worker must use the same Supabase project and owner UUID. PostgreSQL coordinates the owner-scoped queue and lease across processes. Keep Docker privileges confined to the dedicated worker boundary.

Record reviewed application/runner image digests, platform, policy/profile hashes,
resource limits and offline dependency-cache identity. Provision and load the reviewed
profiles and images through the host administration process. Run the existing
[worker doctor](worker-doctor.md) with those exact files before starting consumption.
Archive its projected JSON and exit status. A successful doctor is only a metadata
observation: profile enforcement, tools, cache completeness, namespaces, capacity,
network isolation and cleanup still require controlled execution and security review.
Never substitute weaker profiles or host-process execution to clear a blocker.

## 4. Exercise the complete supported workflow

Start with a credential-free synthetic Vite or declared Express/npm repository whose
exact dependencies exist in the reviewed offline cache. Use the same pinned revision
for healthy and deliberately failing examples. Follow the normal workspace controls;
record run/attempt IDs and distinguish setup, discovery, proposals and actual outcomes.

| Exercise | Required evidence |
| --- | --- |
| Repository intake and source analysis | Pinned SHA, setup prerequisites, source evidence and explicit unsupported cases |
| Review and compile | Selected expectations visible before a new immutable executable run is created |
| Queue and execute | Job/attempt linkage, observed phases, complete scoped outcomes and confirmed container cleanup |
| Healthy and deliberate mismatch | Expected passing checks and an exact failed assertion/stage, not a crash counted as detection |
| Evidence and report | Owner download works; unauthenticated access fails; report identifies the exact attempt |
| History and comparison | Older snapshot remains stable; selected baseline IDs match the intended comparison |
| Pending cancellation | Job becomes cancelled without being reported as executed |
| Active cancellation | Terminal result and cleanup are observed separately; no lease is released merely because time elapsed |
| API/worker restart | Prior results/evidence persist; pending work is preserved without replaying an interrupted attempt |

If a worker exits with a cleanup hold, stop consumption and use the documented
[operator reconciliation](operator-reconciliation.md) process after all workers have
stopped. Do not manually edit the database or remove unfamiliar/live containers.
For private operations or BYOK, perform separate consent and request-only credential
checks only when those capabilities are in the intended demo scope. Otherwise mark
them not tested, rather than inheriting a pass from the credential-free example.

## 5. Rehearse recovery before activation

Stop the API and every worker. Follow [database backup and recovery](database-backup.md)
using the same installed version: create and verify a private snapshot, then restore
only into a new private destination. Retain the original and record snapshot hashes.
Treat backup files as sensitive even when the demo application data is synthetic.

Start the API against the restored copy with workers kept stopped. Verify owner
access to the original run/attempt identities and evidence, preserved pending jobs,
and the documented external evidence-link key rotation behavior if sharing is enabled.
Review cleanup holds and external resources before any worker is restarted. Record
the explicit operator decision to use the restored state; a successful restore never
authorizes activation or replay. Rollback must pair the reviewed code/configuration
with compatible state; this drill does not establish cross-version migration support.

## 6. Record the decision

Keep the acceptance record private. For each gate retain its status, expected and
actual result, source/configuration identity, relevant run/attempt IDs, evidence
location and unresolved blocker. Review logs and metadata before sharing; exclude
tokens, raw database copies and temporary evidence capabilities from public artifacts.

The release decision must identify the intended environment and supported profiles,
known limitations, recovery owner and outstanding checks. Frontend screen-reader,
real-device and independent sandbox security acceptance remain separate requirements.
Do not mark the release checklist complete merely because this runbook exists or
because controlled CI fixtures passed. Public arbitrary-repository execution needs
its independent security and deployment review before enablement.
