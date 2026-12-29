# Account sign-in and personal saved plans

`/login`, `/register` and `/account` provide email/password entry and an account-owned saved-plan workspace. When Supabase Auth and PostgreSQL are configured together, `/` opens this account entry point. The existing operator dashboard remains separately authenticated.

The public configuration endpoint exposes only the validated hosted project URL, publishable key and plan-creation flag. Passwords go directly from the browser to that project's Supabase Auth endpoint; TestAtlas does not proxy or store them. A locked, locally bundled `@supabase/auth-js` client handles sign-in, signup, token refresh and local-scope sign-out. No runtime CDN or privileged API key is used.

Sessions are deliberately in memory for this first release slice: no access or refresh token is written to cookies, localStorage or sessionStorage. Reloading requires another sign-in. Confirmation URLs are scrubbed without adopting tokens from their query or fragment; email verification completes at Supabase and the user then signs in. Set Supabase's Site URL and allowed redirect URL to the deployed application's `/account` address. Keep email confirmations enabled and configure SMTP and Auth rate limits before real-user release. CAPTCHA integration is not provided in this slice; projects requiring it fail closed until that UI is added.

Every data request uses the bearer-only `/api/v2` routes. The API independently verifies the user online, derives the owner UUID and binds it to PostgreSQL RLS. Client-returned user metadata never chooses an owner. The personal workspace lists and paginates owned plans and downloads their bundles; repository plan creation remains controlled by `TESTATLAS_TENANT_PLAN_CREATION_ENABLED`. [Public and private source analysis and reviewed compilation](personal-source-review.md) are available in the personal UI. Private intake and source refresh use explicitly consented, request-only GitHub credentials. Request-only AI drafting is available after explicit source-sharing consent and review revision validation. [Personal queued execution](personal-execution.md), cancellation, saved results and evidence downloads are available behind a separate opt-in. Private/credentialed immediate execution and evidence administration remain follow-up work.

Sign-out clears private DOM state and aborts in-flight workspace requests immediately, requests `scope=local` revocation, and disposes of the client even if revocation fails. The UI reports unconfirmed revocation explicitly. Previously issued access tokens can remain valid until expiry; sign-out is not a claim of immediate access-token revocation. Supabase's configured token expiry and server-side session checks remain release considerations.

Build the committed browser asset from the repository root:

```sh
npm ci --prefix frontend --ignore-scripts --no-audit --no-fund
npm run --prefix frontend build
```

Use Node 22 or newer. The package lock pins Auth client, tslib and esbuild; bundled license notices are shipped with the Python package. CI rebuilds the asset and rejects drift. Browser acceptance runs Chromium, Firefox and WebKit against real disposable PostgreSQL with mocked Supabase Auth traffic, covering email-confirmation handling, credential failures, refresh, account switching, owned bundles, failed logout and memory-only sessions. No hosted account, email delivery, OAuth provider or real user login is exercised by those fixtures.

OAuth, password recovery, durable browser sessions and the remaining personal execution controls are still required follow-up work. The existing [runtime setup](supabase-runtime.md) still requires private database credentials; this UI does not retrieve or provision them.

References: [Supabase password Auth](https://supabase.com/docs/guides/auth/passwords), [signUp](https://supabase.com/docs/reference/javascript/auth-signup), [signOut](https://supabase.com/docs/reference/javascript/auth-signout).
