# Same-revision release candidate review

The offline `tools/release_review.py` command checks the existing install bundles,
workspace browser reports, known-defect benchmark, real container outcomes and
recovery evidence together. It writes a new private JSON index after every required
proof matches the reviewed source revision. It never activates a service, signs or
authorizes a release, migrates storage, calls providers or reads a run database.

## Collect trusted evidence

Use a reviewed source commit with successful **push CI** and **Offline preflight
fixture** runs. For a merged-main candidate, dispatch the existing offline fixture
workflow on that reviewed main revision if no matching Docker run exists. Do not
combine PR merge-checkout artifacts with push artifacts: their source revisions can
differ. Expired/missing artifacts or incomplete runs must be regenerated and reviewed.

Download from the intended trusted GitHub runs using the GitHub UI or your configured
GitHub CLI. Keep the full REST run metadata alongside the extracted artifacts.
Example commands below use placeholders that must be replaced with numeric run IDs
and the full reviewed commit; no access token belongs in these arguments:

```sh
mkdir -m 700 candidate-evidence
mkdir candidate-evidence/ci candidate-evidence/container
gh api repos/Joshva-Jashper/TestAtlas/actions/runs/CI_RUN_ID > candidate-evidence/ci-run.json
gh api repos/Joshva-Jashper/TestAtlas/actions/runs/DOCKER_RUN_ID > candidate-evidence/container-run.json
gh run download CI_RUN_ID --repo Joshva-Jashper/TestAtlas --dir candidate-evidence/ci
gh run download DOCKER_RUN_ID --repo Joshva-Jashper/TestAtlas --name packaged-container-acceptance --dir candidate-evidence/container
python tools/release_review.py --artifacts candidate-evidence \
  --ci-metadata candidate-evidence/ci-run.json \
  --container-metadata candidate-evidence/container-run.json \
  --expected-source FULL_REVIEWED_COMMIT --output candidate-review.json
```

The CI download must preserve these per-artifact directories: the two
`installed-wheel-python-3.12`/`3.13` directories, `workspace-chromium`,
`workspace-firefox`, `workspace-webkit` and `known-defect-benchmark`. The container
directory contains the extracted `packaged-container-acceptance` artifact, including
its report and synthetic evidence. The command finds each required report uniquely;
ambiguous duplicates are refused. Keep the evidence root and all path ancestors under
operator control. Install GitHub CLI separately if using those collection commands;
the reviewer itself uses only the Python standard library and adjacent
`tools/release_bundle.py` from the reviewed checkout.

Artifact/run metadata must come from a trusted GitHub source. Hashes and local copies
are integrity/coherence checks, not independent authorship verification or signatures.
Neither editing a report nor passing this command can grant production approval.

## Required checks

- Successful run metadata from the same repository, expected workflows and source
  revision; CI must be a push run. Docker may be push or manual dispatch.
- Both successful isolated Python 3.12/3.13 install reports, verified release ZIPs,
  exact manifest/requirements/wheel hashes and matching wheel/bundle identities.
- All three JUnit reports with actual engine/version and source properties, no failed
  or skipped cases, and the same complete workspace scenario identities. Personal
  account scenarios and each of the four operator-workspace modules must be present;
  matching operator-only reports cannot silently omit the account boundary.
- The unchanged known-defect plan and ten-variant calibration: eight modeled faults
  detected, one known blind spot missed, zero healthy false failures and thirty
  recorded outcomes. The miss remains visible in the review index.
- Healthy and known-defect container runs with complete scoped outcomes, confirmed
  cleanup, matching installed wheel and recorded evidence size/hash verification.
- Matching recovery snapshot identity, restored evidence count, pending work preserved
  without replay, external link-key rotation checks and unchanged originals/snapshot.

The tool hashes every referenced benchmark/container artifact; it does not interpret
screenshots, traces or response bodies or execute downloaded code. Relative artifact
paths cannot escape the evidence directory. Referenced captures are limited to 5 MiB
each and 64 MiB per proof group. Report parsing and bundle limits also remain bounded.
Only projected counts, versions, workflow references and checksums enter the index;
raw capture bytes, test inputs, private report fields and credentials are not copied.

## Outcome and remaining decisions

Success returns exit code 0 and `status: evidence_verified`. The output file is created
with mode 0600 and never overwrites an existing path. Inputs remain unchanged. Failure
returns exit code 2 with a fixed reason, without creating a passing index; interruption
returns 130. Use a new output name after correcting or regenerating evidence.

Every successful index retains `requires_operator_review: true`,
`release_authorized: false`, `production_ready: false` and
`authorship_verified: false`. Clean-host worker setup, deployment configuration,
independent sandbox security, full accessibility/real-device review and explicit
operator authorization remain pending gates. An index records controlled evidence;
it does not certify arbitrary repositories or silently close those release gates.

The browser and package workflows produce the source/proof records needed by this
command. Its unit suite exercises mismatches and incomplete inputs. Reviewers should
run it on the actual same-revision CI/Docker artifacts before a release decision;
archiving that JSON does not itself publish or deploy the candidate.

Collection command references: [GitHub CLI API](https://cli.github.com/manual/gh_api)
and [workflow artifact download](https://cli.github.com/manual/gh_run_download).

Execution-check totals can include the same named check applied to separate scenarios.
The container index records total check evaluations and distinct labels separately;
each scenario's outcomes and evidence still require their own complete proof.

The dedicated CI fixture uses a checksum-verified, unchanged vendored copy of its
already-pinned upstream seccomp profile, with license/provenance beside it. This
removes the raw-file HTTP download from setup. Profile updates remain explicit
reviewed changes; the review command never substitutes or weakens sandbox profiles.
