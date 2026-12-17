# Reviewed OpenAPI GET query inputs

Source-backed API contract tests can now include bounded query parameters. The compiler constructs
ordinary scalar JSON data from pinned OpenAPI parameter schemas; it never executes model-authored
code, uses credentials as query input, or concatenates parameter values into a URL.

```json
{
  "openapi": "3.1.0",
  "paths": {
    "/api/items": {
      "get": {
        "parameters": [
          {"name":"limit","in":"query","required":true,
           "schema":{"type":"integer","minimum":2,"maximum":10}},
          {"name":"search","in":"query","required":true,
           "schema":{"type":"string","minLength":3,"maxLength":30}}
        ],
        "responses": {"200":{"description":"Success"}}
      }
    }
  }
}
```

This profile chooses `limit: 2` and a deterministic synthetic search string. Review the actual values
in the compilation preview before creating the executable run. Schema-valid inputs may still refer
to nonexistent resources or invalid business state. Success statuses are documented expectations,
not proof that generated input values are meaningful to the application.

## Supported profile

- Required and optional query parameters with scalar `string`, `integer`, `number` or `boolean` schemas.
- Bounded enum choices, inclusive numeric minimum/maximum, and string minLength/maxLength.
- Standard form serialization with default/true explode and false allowReserved/allowEmptyValue.
- Path-item parameters inherited by the operation; an operation overrides the same location/name.
  Duplicate identities within one parameter list are rejected rather than guessed.
- At most eight emitted parameters, twelve declarations per layer, 64-character ASCII names,
  nonempty printable strings of at most 80 characters, numeric magnitudes at most one million,
  and 512 characters in the ASCII JSON representation of all values.
- Fixed scalar serialization: booleans become `true`/`false`; Playwright's `params` option performs
  URL encoding, including reserved characters inside values. Redirects remain disabled.

String formats/patterns, exclusive bounds, arrays/objects, references, alternate serialization,
request bodies remain unsupported. Bounded identifier path parameters are described in
[path-contracts.md](path-contracts.md). A bounded non-credential header allowlist is supported through
[header-contracts.md](header-contracts.md); other headers and required cookies remain
unsupported. Declared HTTP bearer authentication uses separate execution-only headers.
Credential-like parameter names are rejected, and recognized credential values in enum choices
are not copied into source facts or model context. This is not a general secret detector.

Defaults and examples are not chosen as executable input data. Supported enum choices take the first
bounded valid value; otherwise deterministic schema-compatible values are synthesized. Unsupported
parameters make the operation non-executable; the compiler does not omit required inputs and pretend
the original request is covered. Existing parameter-free GET contracts remain supported.

## Evidence, execution and comparison

The source excerpt includes inherited and operation-level declarations. Source facts contain the
selected typed input map, and compilation re-derives it from evidence and verifies an exact typed
match. Model proposals cannot supply arbitrary query values. The explicit review gate, commit/source
binding and immutable compiled-plan creation remain unchanged.

Compiled definitions save `query_params` as data. Portable exports and the isolated hosted runner use
the same platform-owned Playwright implementation. No extra host access, command override, network
access or provider credential enters the workload. Empty query data is omitted from serialized legacy
plans. Workflows and UI tests cannot attach standalone query maps.

Comparisons include query data in the exact check definition. A changed query is a changed test
rather than a direct regression comparison. Failed query checks include an unconfirmed synthetic-input
hypothesis and ask for business/data validity review; they do not establish an application defect.

Tests cover inherited overrides, unsupported constraints and prerequisites, type/budget enforcement,
credential-like values, tampered evidence and changed-input comparisons. Real Playwright export checks
verify boolean and reserved-character encoding. Dedicated Express/Redis fixtures require the generated
query value or return HTTP 400, so they verify the input is actually delivered to the application.
