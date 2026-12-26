# Fresh API environment acceptance — 26 December 2026

Result: **passed for the controlled runtime-only API scope**, not whole-host release
acceptance. The machine was an existing Linux workspace (kernel 6.18.64); only the
Python environment and probe state were fresh. No Docker command was available.

Source: `8d15a9abf1299772d9b1ab467f70569b27aae1e4`, version 0.1.0, Python 3.12.16.
The [projected probe report](local-api-8d15a9a.json) records all 46 successful checks
and verification of 103 installed package files. It contains synthetic fixture
metadata, not owner credentials, database contents or application captures.

## Procedure and observed results

1. Built a wheel from the clean source revision and exported hash-locked runtime
   requirements from `uv.lock`, excluding development dependencies and the project.
2. Created a separate Python 3.12 environment, installed requirements with
   `--require-hashes`, built/verified/unpacked a release bundle and installed its
   wheel with `--no-deps`. `uv pip check` reported 152 compatible installed packages.
3. Ran the existing `tests/acceptance/installed_wheel.py` probe with the new
   environment's Python under `-I`, supplying the verified wheel, release directory,
   expected source SHA and a new report path. The probe exited 0.

| Scope | Observed result |
| --- | --- |
| Installation | Isolated environment, site-packages origin, runtime-only dependencies and installed bytes verified |
| Real HTTP process | Uvicorn liveness, owner authentication, private readiness, assets and workspace responses passed |
| Missing storage | Readiness failed without recreating storage; liveness remained available |
| Controlled repository workflow | Mocked GitHub intake, pinned setup, source analysis, review and compilation passed |
| Export | Downloaded plan identity and generated Python syntax verified |
| Missing worker | Setup/execution requests recorded the intended blockers; no repository execution was claimed |
| Recovery | Installed snapshot verification, review-required restoration, restored plan/blocked-attempt identity and authentication passed |

## Local artifact identities

| Artifact | SHA-256 |
| --- | --- |
| Locally built release ZIP | `2b1283aa075e18ea95d4e11dd237ff615d7a61f2674b1c96013715a222d0675c` |
| Installed wheel | `157807b051d79faa0aa1a0682131831ef7c998795fcd2b946436f2a5ed5ea67e` |
| Runtime requirements | `09ddf300251db5c4d543207fa3d868c4f5a0c2983339681d46c476621f616e9f` |

These identify locally generated files, not an official signed release or a claim
of byte identity with CI artifacts. The requirements export header includes the
local invocation; exact exported bytes can differ from another invocation.

## Still unverified here

This probe used controlled GitHub metadata and no live provider. It did not test a
real private repository, a newly provisioned OS, Docker/profile enforcement,
dependency-cache completeness, actual application execution, browser interactions,
public TLS/reverse-proxy configuration or production storage/capacity. Restoration
covered saved blocked attempts, not new executed screenshot/trace evidence on this
host. The separate packaged Docker CI drill covers controlled executed recovery.

Continue with the [clean-host runbook](../clean-host-acceptance.md). Keep its worker,
deployment, independent security and operator activation gates open. The successful
probe does not authorize service activation, worker startup or a database migration.
