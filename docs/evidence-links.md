# Short-lived evidence download links

The authenticated run API can issue a link granting temporary read access to one
saved artifact. Anyone holding that link can download that file until expiry;
the link grants no access to plans, other artifacts or the private dashboard.
Link issuance is an explicit owner action. Normal authenticated downloads remain
available independently of this feature.

## Configuration and API

Set `TESTATLAS_ARTIFACT_LINK_SECRET` to a private random secret of 32..256 characters,
separate from `TESTATLAS_RUN_ACCESS_TOKEN` and all provider/test credentials. Use the
same signing secret across service instances. Leaving it unset disables issuance
and redemption (503). Configuration requires run access and rejects reuse of its
password as the signing key; configuration error strings hide input values.

Create a link using ordinary run authentication:

```http
POST /api/v1/runs/{run_id}/executions/{attempt_id}/artifacts/{artifact_id}/link
Authorization: Basic ...
Content-Type: application/json

{"lifetime_seconds":120}
```

The lifetime defaults to 120 seconds and must be an integer from 30 to 300. The
response contains `download_url` (a relative URL) and an absolute UTC `expires_at`.
The URL has the form `/evidence-download#grant=...`. It does not contain the owner's
password or signing secret. Issuance checks run/attempt scope, purge status and
stored size/hash integrity before signing.

## Browser and non-browser downloads

Open the returned URL in a browser. The small download page immediately removes
the fragment from the address bar and offers a **Download evidence** button. Its
script redeems the capability by sending `Authorization: Bearer ...` to
`POST /api/v1/evidence-downloads`. No owner login is required in that browser.

The fragment is not sent in HTTP URLs. The page uses no cookies, local/session
storage, analytics or external resources; it omits ambient credentials and
referrers on its fetch. A hash-based Content Security Policy allows only the fixed
bridge script and same-origin connection. Responses use `no-store` and
`no-referrer`. The download is an attachment with a bounded safe filename.

Non-browser clients can extract the capability after `#grant=` and send it in the
same Bearer header to the redemption endpoint. Do not move it into a query string
or path. Protect the returned link and issuance response as temporary credentials;
avoid logging response bodies or authorization headers. Deployment still requires
TLS and appropriately configured logs. The capability's signed payload is
readable, containing identifiers/digests rather than file contents.

## Expiry, scope and revocation

The fixed HMAC-SHA256 capability binds the run, attempt, artifact, complete artifact
metadata digest, issuance/expiry times, version and a random nonce. Signatures are
verified before claims are parsed. Encoding, claims and TTL are bounded; expired
or future-dated capabilities are rejected with a fixed 401 message. There is no
algorithm selection supplied by a client.

Each redemption rechecks scope, metadata, current purge state and actual file
integrity. Metadata changes invalidate the grant; corrupt files return 502 and
known purged files return 410. Wrong origins are rejected. The ordinary private
API still requires its original authentication and does not accept this grant.

Capabilities are reusable during their short lifetime; they are not single-use
and are not persisted. Rotating the signing secret revokes all prior grants.
Rotating only the run-access password does not revoke existing grants. Restarting
with the same signing key preserves valid grants until their original expiry.
Purging evidence invalidates new reads, but cannot retract bytes already read or
downloaded. Per-link revocation, issuance audit history, tenant-specific permissions
and a dashboard link-creation control remain future work. The existing dashboard
continues using authenticated artifact downloads.
