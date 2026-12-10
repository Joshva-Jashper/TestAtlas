# Ephemeral Redis for Express tests

The Express setup profile can request one exact-version Redis dependency in the root
`testatlas.setup.json` declaration:

```json
{
  "version": 1,
  "profile": "node-npm-express",
  "port": 3000,
  "health_check_path": "/health",
  "services": [{"type":"redis","version":"7.0.15"}]
}
```

Choose the exact Redis version supplied by the operator-approved application image. The worker
checks the image's `redis-server --version` output; it does not download or guess a version.
The existing Express prerequisites (npm lockfile, exact Node pin, root scripts and explicit readiness)
still apply. Source inference records the complete dependency declaration at the pinned commit,
and runner planning requires that matching high-confidence evidence. Unknown service types, remote
hosts, credentials, command overrides, duplicate services and application port 6379 are rejected.
Omitting `services` preserves ordinary Express behavior. Vite dependency services remain unsupported.

## Runtime behavior

Redis runs as the same unprivileged application user inside that run's existing application container,
not as a production service or another host/container namespace. It shares the application's memory,
CPU, PID, filesystem and watchdog limits. This avoids a separate service container or orphan lifecycle;
it is not process isolation between the application and its own database.

The worker supplies a non-secret `REDIS_URL=redis://127.0.0.1:6379/0`, verifies the declared binary
version, starts Redis with fixed arguments, and checks a bounded RESP PING before npm install/build
or application startup. The `dependencies` phase and fixed failure reasons distinguish unavailable
runtime, version mismatch, failed start and failed Redis readiness. Raw dependency output or key
values are not persisted as explanations.

The fixed configuration binds only workload loopback, enables protected mode, selects one database,
disables scheduled RDB saves and append-only persistence, and uses `/tmp` within the existing bounded
tmpfs. Defaults cap Redis at 64 MiB with no eviction and 32 clients. Overall application cgroup limits
remain the isolation boundary: repository code controls its own data and may change or disrupt its
Redis instance, but receives no host access or platform credentials. No external ports, host volumes,
authentication secret store or outside Redis connection is introduced.

Application/container teardown removes both processes and their temporary data on success, failure
and cancellation. The existing container watchdog also bounds their lifetime after worker loss.
An unconfirmed container cleanup still retains the worker reconciliation hold. This does not promise
durable data, per-process availability or production database security.

## Operator image and verification

Provision an approved digest-pinned Node application image containing the required `redis-server`
binary and the application's offline npm cache. The workload never runs apt/npm online to obtain
Redis or dependencies. An image without the requested runtime fails before repository install hooks.
Image building remains an operator responsibility, outside untrusted execution.

The controlled CI image installs Debian Redis during its trusted build stage and retains the Express
fixture cache. Tests derive the exact fixture declaration from that image, run a real Express/Redis
application through UI/API checks twice, and verify that each run starts with fresh state. A mismatched
Redis version fails before installation/startup and still removes the application container. Unit tests
also cover missing binaries, failed starts/readiness, cancellation, bounded fixed arguments and matching
source evidence. These development fixtures do not replace independent production sandbox review.

Still unsupported: persistent/shared databases, separate service containers, arbitrary Docker Compose,
PostgreSQL/MySQL, user-supplied Redis commands/configuration, multi-service applications and Vite
service orchestration.
