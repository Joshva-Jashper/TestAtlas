# Staged Supabase access-token identity

`SupabaseIdentityVerifier` checks a supplied access token against the configured
hosted project's Auth `/auth/v1/user` endpoint. It returns only the server-reported
user UUID, ignoring user-editable metadata. It does not decode unverified JWT claims
to establish identity. The configured project reference fixes the HTTPS destination;
redirects are refused and only modern publishable keys are accepted as API keys.

Tokens must be bounded `SecretStr` inputs without whitespace/control characters.
Requests have an overall ten-second deadline and bounded JSON responses. Auth
rejections are distinct from network, upstream, malformed-body and service failures,
with fixed messages rather than response bodies or transport exception details.
Anonymous and non-authenticated-role user objects are rejected. Accepted users need
a valid UUID and the authenticated audience. Neither token values nor user metadata
are returned in the identity record; tokens are not saved to a database or cache.

The optional [tenant plan API](tenant-read-api.md) now uses this component when
explicitly injected during application construction. It remains disabled by default
and does not replace current HTTP Basic authentication.
It does not provide registration, login, email-verification enforcement, refresh,
logout, OAuth redirects, CSRF protection, session revocation or tenant authorization.
Those flows and resource ownership checks must be implemented before activation.
There is no fallback to the legacy owner credential when this verifier rejects a
token. Tests use mocked Auth responses; no real account/login is exercised here.

The unified store binds the verified UUID to each PostgreSQL transaction and enforces ownership through forced RLS under a non-login backend role. Browser-submitted owner IDs never replace it. The operator dashboard separately uses its explicit configured Auth owner. Real hosted login and cross-user acceptance remain necessary before release.

Reference: [Supabase getUser](https://supabase.com/docs/reference/python/auth-getuser).
