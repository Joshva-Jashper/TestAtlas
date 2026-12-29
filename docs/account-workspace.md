# Account sign-in and personal saved plans

`/login`, `/register` and `/account` provide email/password entry and an account-owned saved-plan workspace. When Supabase Auth and PostgreSQL are configured together, `/` opens this account entry point. The existing operator dashboard remains separately authenticated.

The public configuration endpoint exposes only the validated hosted project URL, publishable key and plan-creation flag. Passwords go directly from the browser to that project's Supabase Auth endpoint; TestAtlas does not proxy or store them. A locked, locally bundled `@supabase/auth-js` client handles sign-in, signup, token refresh and local-scope sign-out. No runtime CDN or privileged API key is used.

Sessions are deliberately in memory for this first release slice: no access or refresh token is written to cookies, localStorage or sessionStorage. Reloading requires another sign-in. Confirmation URLs are scrubbed without adopting access or refresh tokens from their query or fragment; email verification completes at Supabase and the user then signs in. The separately enabled password-recovery flow exchanges only a one-time recovery hash after explicit confirmation, as described below. Set Supabase's Site URL and allowed redirect URL to the deployed application's `/account` address. Keep email confirmations enabled and configure SMTP and Auth rate limits before real-user release. CAPTCHA integration is not provided in this slice; projects requiring it fail closed until that UI is added.

Every data request uses the bearer-only `/api/v2` routes. The API independently verifies the user online, derives the owner UUID and binds it to PostgreSQL RLS. Client-returned user metadata never chooses an owner. The personal workspace lists and paginates owned plans and downloads their bundles; repository plan creation remains controlled by `TESTATLAS_TENANT_PLAN_CREATION_ENABLED`. [Public and private source analysis and reviewed compilation](personal-source-review.md) are available in the personal UI. Private intake and source refresh use explicitly consented, request-only GitHub credentials. Request-only AI drafting is available after explicit source-sharing consent and review revision validation. [Personal queued execution](personal-execution.md), cancellation, saved results and evidence downloads are available behind a separate opt-in. Private/credentialed immediate execution and evidence administration remain follow-up work.

Sign-out clears private DOM state and aborts in-flight workspace requests immediately, requests `scope=local` revocation, and disposes of the client even if revocation fails. The UI reports unconfirmed revocation explicitly. Previously issued access tokens can remain valid until expiry; sign-out is not a claim of immediate access-token revocation. Supabase's configured token expiry and server-side session checks remain release considerations.

Build the committed browser asset from the repository root:

```sh
npm ci --prefix frontend --ignore-scripts --no-audit --no-fund
npm run --prefix frontend build
```

Use Node 22 or newer. The package lock pins Auth client, tslib and esbuild; bundled license notices are shipped with the Python package. CI rebuilds the asset and rejects drift. Browser acceptance runs Chromium, Firefox and WebKit against real disposable PostgreSQL with mocked Supabase Auth traffic, covering email-confirmation handling, credential failures, refresh, account switching, owned bundles, failed logout and memory-only sessions. No hosted account, email delivery, OAuth provider or real user login is exercised by those fixtures.

OAuth, durable browser sessions and the remaining personal execution controls are still required follow-up work. Hosted password recovery and email delivery still require deployment acceptance. The existing [runtime setup](supabase-runtime.md) still requires private database credentials; this UI does not retrieve or provision them.

References: [Supabase password Auth](https://supabase.com/docs/guides/auth/passwords), [signUp](https://supabase.com/docs/reference/javascript/auth-signup), [signOut](https://supabase.com/docs/reference/javascript/auth-signout).


## Password recovery

Recovery is disabled by default. Configure and test all of the following before setting
`TESTATLAS_TENANT_PASSWORD_RECOVERY_ENABLED=true`:

1. Set Supabase Auth's Site URL to the deployed HTTPS `/account` URL, without a query,
   fragment or trailing slash. Allow that exact URL as a redirect.
2. Configure a trusted custom SMTP provider, delivery limits and Auth rate limits.
   New Free projects using Supabase's default SMTP cannot customize email templates;
   custom SMTP or a plan with template customization is required for this flow.
3. Set the **Reset Password** email template link to:

   ```html
   <a href="{{ .SiteURL }}#type=recovery&amp;token_hash={{ .TokenHash }}">Reset password</a>
   ```

   Keep the hash in the fragment; it must not be a query parameter. Disable email
   tracking/link rewriting for Auth mail and verify the delivered link. The default
   `ConfirmationURL` template, PKCE codes and access/refresh-token fragments are not
   accepted by this flow. Do not change the signup confirmation template.
4. Test delivery to a controlled address, cross-device link opening, expiry, reuse,
   password-policy errors, reset completion and subsequent sign-in on the actual
   hosted project. Confirm disabled recovery hides the entry point. Enable the UI
   only after the template, SMTP and redirect configuration is ready.

**Forgot password?** sends a reset request directly to the configured Supabase Auth
project. The page gives the same response for known/unknown email addresses and
upstream delivery/rate-limit failures; it does not claim an email was delivered.
Provider rate limits remain necessary; the UI is not an anti-abuse boundary.

The landing page immediately removes the URL fragment. It accepts only `type=recovery`
and a bounded URL-safe `token_hash`, rejects extra/duplicate parameters and waits for
**Continue password reset** before `verifyOtp` consumes the link. No access/refresh
URL tokens, arbitrary return URLs or owner IDs are accepted. The hash stays only in
memory until confirmation; reloading requires reopening the original email link.
The reset session also stays in memory, never opens the personal workspace, and is
used only by this UI to call `updateUser` after password confirmation. This is a UI
flow restriction, not a distinct Supabase token permission scope.

After success, local-scope sign-out and client disposal return the user to password
sign-in. Failed remote revocation is reported. Other browser sessions and existing
access-token lifetimes remain governed by Supabase; this does not promise global
session revocation. Raw provider errors, hashes and passwords are not displayed.

Three-engine browser acceptance uses mocked Supabase Auth with real disposable
PostgreSQL. It covers private reset-request responses, confirmation before exchange,
invalid/expired/reused links, rejected and successful password changes, expired
sessions, failed revocation, storage isolation and no workspace API calls during
recovery. It does not send real emails or alter hosted Auth configuration.

References: [password reset request](https://supabase.com/docs/reference/javascript/auth-resetpasswordforemail),
[token verification](https://supabase.com/docs/reference/javascript/auth-verifyotp),
[email template variables](https://supabase.com/docs/guides/auth/auth-email-templates),
[Free project email-template changes](https://supabase.com/changelog/46599-changes-to-email-template-customisation-on-free-tier).
