# Dedicated-worker configuration inspection

Run this command on the dedicated Linux worker before consuming jobs. Use the same
administrator-reviewed files and preloaded digest-pinned images as the execution
worker. The command reads configuration and Docker metadata; it does not open or
create a run database, fetch a repository, pull images, create/start/exec/remove a
container, claim a worker slot or execute application code.

```bash
python -m testatlas.sandbox.doctor \
  --policy /private/testatlas/app-policy.json \
  --seccomp /private/testatlas/app-seccomp.json \
  --apparmor /private/testatlas/app.apparmor --apparmor-name testatlas-app \
  --runner-policy /private/testatlas/runner-policy.json \
  --runner-seccomp /private/testatlas/runner-seccomp.json \
  --runner-apparmor /private/testatlas/runner.apparmor --runner-apparmor-name testatlas-runner
```

Policy schemas and required deployment controls are described in
[execution worker setup](execution-worker.md#dedicated-worker-configuration).
Application policies must contain exactly `security` and `limits`; runner policies
use `RunnerPolicy`. Each policy file is limited to 1 MiB. Do not put credentials
in these files. Inspecting a worker does not authorize hosted untrusted workloads.
Keep Docker privileges off the internet-facing API.

## Report and recovery

The command emits one JSON object, without raw daemon output, file contents, image
names, filesystem paths or exception details. Exit code **0** means all six checks
were observed; **1** means a blocker was found. Invalid CLI arguments retain normal
argparse behavior. `runtime_verified` and `admission_guaranteed` always remain false.

| Check | Observation |
| --- | --- |
| `configuration` | Application and runner schemas, resource-limit ranges and offline-only network policy |
| `application_profiles` | Application profile names, file availability/size and expected SHA-256 hashes |
| `runner_profiles` | Runner profile names, file availability/size and expected SHA-256 hashes |
| `daemon_capabilities` | Local daemon reports Linux, userns/rootless, AppArmor, seccomp, cgroup v2 and memory/swap/PID/CPU limit support |
| `application_image` | Preloaded application image reports the exact expected digest/platform and no declared volumes |
| `runner_image` | Preloaded runner image reports the exact expected digest/platform and no declared volumes |

`checks` contains completed observations, while `blocked_check` and `reason_code`
identify the first refusal. A blocked check also leaves later checks unobserved.
Fix that prerequisite and rerun explicitly. The command does not retry, repair files,
load profiles, provision images, remove resources or weaken isolation settings.
Docker operations are limited to one `info` and two `image inspect` calls, each with
a 10-second deadline and combined stdout/stderr ceiling of 64 KiB. The daemon phase
has a 30-second overall deadline and uses the existing local Unix-socket-only client.

## What still needs acceptance

An `observed` report is not an execution pass, security certification or promise
that the next job will fit. It does not verify loaded AppArmor profile contents,
profile enforcement, rootless/userns mappings, Chromium namespaces, image tools,
cached dependency completeness, runtime versions, available host capacity, application
readiness, Redis support, database permissions/locks, network isolation or cleanup.
Operators must still perform the reviewed clean-host setup and controlled end-to-end
execution, including security-profile loading and independent sandbox review.

The actual backends use the same daemon/image/profile validation routines and recheck
their prerequisites at execution time. Diagnostics do not reserve resources; daemon
configuration and images can change after inspection. The controlled Docker fixture
checks the diagnostic against real preloaded images and confirms that its container
inventory is unchanged. This fixture does not close general clean-host acceptance.
