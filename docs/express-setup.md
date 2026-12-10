# Express/npm application setup

TestAtlas supports a single root Express application through the existing offline Node/npm worker.
The Vite profile remains available. Express setup uses explicit readiness data rather than executing
JavaScript to discover a port or guessing that the application root is healthy.

Add [testatlas.setup.json](../examples/testatlas.setup.json) at the repository root and commit it:

```json
{
  "version": 1,
  "profile": "node-npm-express",
  "port": 3000,
  "health_check_path": "/health"
}
```

The root application must declare `express` directly in dependencies or devDependencies, an npm
lockfile, an exact Node version in `.nvmrc` or `package.json#volta.node`, and a nonempty `start` script.
An optional nonempty `build` script is supported. Existing package-manager, exact-version conflict,
readability and Node-engine checks still apply. Mixed recognized Vite/Express roots and non-npm
lockfiles remain unsupported. Monorepos and other databases or dependent services need further profiles.

The declaration accepts version/profile/port/readiness path and an optional bounded
[Redis dependency](redis-dependency.md). Version must be integer 1 and port
an integer from 1 through 65535. Paths are concrete same-origin ASCII paths; remote URLs, authority
paths, encoded characters, query strings, fragments, dot segments and code are rejected. No command,
environment, credential or header overrides are accepted. Duplicate properties and declarations over
4 KiB are rejected. The inspector reads the file at the pinned commit within this size bound.

Inference retains source evidence for the declared profile, port and readiness path, plus Express
dependency and npm/runtime/script evidence. Runner planning requires those matching high-confidence
facts before accepting a ready setup. A declaration with missing prerequisites stays blocked; an
invalid declaration does not silently fall back to Vite. A ready plan is not proof that installation
or startup will succeed.

## Execution boundary

The fixed steps remain `npm ci`, optional `npm run build`, then `npm run start` inside the isolated
application container. The worker supplies a controlled `PORT` environment variable for this profile;
configure the app to bind that port on loopback or otherwise make it reachable inside the workload
network. Arbitrary environment overrides are not introduced. Npm lifecycle and application scripts
are still arbitrary repository code and require the same sandbox controls.

The worker verifies the exact Node version against an operator-approved, preloaded digest-pinned
image. Dependencies must be present in its approved `/opt/testatlas/npm-cache`; installation remains
offline and the workload network still denies egress. Missing cache contents fail installation—there
is no silent network install or host fallback. Image identifiers may include an explicit registry
port while retaining digest identity checks and `--pull=never`.

Readiness performs a bounded HTTP GET to `127.0.0.1` at the declared port/path, requiring HTTP 200.
Redirects are not followed and no response body/business-health assertion is inferred. Thus `/health`
may pass even when `/` intentionally returns 404. After readiness, the existing UI/API test runner
uses the live application within the same isolated network. Build/start/readiness failures preserve
phase/error categories and cleanup behavior. Temporary preflight readiness is distinct from test
success or a deployed service.

Use existing declared UI contracts, OpenAPI GET checks and API workflows for tests. Express router
code is not automatically interpreted as complete functional requirements. The BYOK provider/model
adapters and execution-only test-credential boundary are unchanged; provider keys never enter setup.

## Controlled verification

CI builds a controlled Express 5.1.0 fixture cache with lifecycle scripts disabled during cache
construction, resolves the resulting image to a digest, and uses its generated lockfile for that
fixture. This is a trusted cache-builder step, separate from offline untrusted application execution;
it is not an automatic image builder for submitted repositories or a production cache approval.

The Docker fixture verifies a real Express dependency installation, build/start, declared `/health`
readiness despite a 404 root, passing UI/API tests and teardown. A second fixture uses the wrong
readiness path and verifies failure plus teardown. Unit/API checks cover pinned reads, invalid paths,
overrides, size/duplicate-key bounds, missing evidence, version/lockfile blockers and mixed frameworks.
Independent production sandbox review and multi-tenant deployment gates remain outstanding.
