# Review-only TLS proxy handoff

`python -m testatlas.deployment.proxy --plan PRIVATE_PLAN.json --output NEW_REVIEW.conf`
generates a standalone nginx configuration. It never installs nginx, starts a service,
changes Supabase, enables account controls or activates worker routes. Output creation
is exclusive and mode 0600; use operator-controlled parent directories.

The JSON plan supplies a canonical `hostname`, absolute `certificate` and
`certificate_key` paths, optional `listen_port` (8443) and `api_port` (8000), and a
`workers` list of `{ "owner_id": "EXISTING_AUTH_UUID", "port": 8766 }` entries.
Use real assigned owner UUIDs and distinct ports. Values are configuration metadata;
private keys, bearer tokens and database passwords do not belong in the plan.
Duplicate keys/owners/ports, arbitrary upstream hosts, configuration injection and
non-normalized certificate paths are rejected.

The generated listener binds to loopback and terminates TLS. Each account prefix
forwards only to its fixed loopback worker, stripping the account prefix and preserving
`/api/worker/v1/`. Unknown worker prefixes return 404. Every worker must still verify
Supabase identity against its fixed owner; routing is not an authorization boundary.
The fallback forwards to the loopback account API. Run the API with proxy headers
trusted only from the reviewed local TLS proxy so its origin checks see HTTPS.

Worker requests have a 256 KiB limit, matching the gateway. Request and response
buffering and upstream retries are disabled. Worker cookies are removed; Authorization
is forwarded. Access logs are disabled and the configuration must stay separate from
body/header debugging or third-party request capture. Review error logs and surrounding
infrastructure before using real credentials. Do not add variables to upstream addresses.

Validate the output with the installed nginx version and real certificate files using
`nginx -t -p PRIVATE_RUNTIME_DIRECTORY/ -c ABSOLUTE_REVIEW_CONFIG -e stderr`.
Keep that runtime directory private; nginx's relative pid/temp paths use it. Read nginx's
complete output and review certificates, TLS trust, owner assignments, origin/port,
firewall and process supervision before any manual activation. Match the printed HTTPS
origin in worker `--browser-origin`, Supabase redirect settings and browser URLs.
Enable the account UI flag only after the route is reviewed and validated.

Acceptance starts an isolated temporary loopback TLS listener with synthetic certificates
and test upstreams. It verifies TLS trust, path mapping, Authorization/body forwarding,
cookie removal, unknown-owner rejection and Host rejection. CI extracts the distribution
nginx binary without installing/starting its system service. This is controlled proxy
acceptance, not hosted deployment, real-user Auth or sandbox security approval. The
public listener, production supervision and independent release gates remain unconfigured.
