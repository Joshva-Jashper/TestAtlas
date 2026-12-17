# Reviewed OpenAPI GET header inputs

The source compiler can now generate bounded non-credential headers for standalone
reviewed API GET tests. The initial allowlist is:

- `Accept-Language`
- `X-API-Version`
- `X-Request-ID`
- `X-Correlation-ID`

Names are case insensitive and saved in lowercase. The same header/location in an
operation overrides a path-item declaration, regardless of casing. Duplicate header
identities within a single layer are rejected. Query and path names retain their
existing case-sensitive identity and separate value maps. See the
[OpenAPI Parameter Object](https://spec.openapis.org/oas/v3.1.0.html#parameter-object)
for general header/serialization semantics; this implementation supports the bounded
subset below.

```json
{
  "openapi": "3.1.0",
  "paths": {
    "/api/items": {
      "get": {
        "parameters": [
          {"name":"X-API-Version","in":"header","required":true,
           "schema":{"type":"integer","enum":[2]}},
          {"name":"Accept-Language","in":"header","required":false,
           "schema":{"type":"string","enum":["en-GB"]}}
        ],
        "responses":{"200":{"description":"Success"}}
      }
    }
  }
}
```

The preview shows `header_params: {"x-api-version":"2","accept-language":"en-GB"}`.
Required and optional supported declarations both produce reviewed synthetic inputs.
Review whether the selected version/language/context is meaningful before execution;
schema-valid values do not establish application business validity. Defaults and
examples are not selected as input data. A supported enum contributes its first
value; otherwise the existing deterministic scalar generator is used.

## Profile and boundaries

Supported schemas are scalar string, integer, number and boolean inputs with the
existing bounded enums, string length and inclusive numeric constraints. The header
profile uses `simple` serialization, omitted/false `explode`, and omitted/false
`deprecated`. Arrays/objects, references, formats/patterns, alternate serialization
and unsupported declaration fields block the operation. Each parameter layer keeps
its twelve-declaration cap.

At most four headers are emitted. Saved values must be nonempty printable ASCII
strings of at most 80 characters, with no leading/trailing whitespace or control
characters. Booleans serialize as `true`/`false`; other scalar values use their
string representation. All header values together fit 512 ASCII-JSON characters.
Recognized literal credential values and Basic/Bearer prefixes are rejected. This
is a limited literal filter, not a general secret scanner; headers must contain
public synthetic data.

Header names outside the allowlist are unsupported even when optional. The profile
cannot set Host, routing/forwarding, cookie, connection/framing, Content-Type,
Accept, Authorization or arbitrary custom headers. Authentication continues through
the existing declared HTTP bearer security scheme and separate execution-only
credential input. It cannot be embedded in `header_params`. The OpenAPI special
header parameter definitions are not a substitute for that security scheme.

Saved test validation enforces the allowlist/value rules and limits these inputs
to standalone API GET checks. UI/discovery cases and resource workflows cannot use
this field. General authenticated-page discovery and arbitrary request headers
remain unsupported.

## Evidence, review and execution

Header values are bound to pinned parameter evidence and source facts. Compilation
recomputes them and rejects tampering or a mismatch with the fact. The review panel
shows escaped synthetic values before the user compiles the run. Empty header maps
are excluded from serialized legacy plans/facts. Adding or changing a header value
changes the test definition used in execution comparisons.

Exported and hosted Playwright tests send these values through request-context
headers. Values are not appended to the URL or placed in the query. Existing bearer
credentials are added separately to Authorization for the selected test only;
case-local request contexts preserve credential isolation. Redirects remain disabled.
Failure explanations note that synthetic header values may not match the app's
supported version or context, without inferring an application defect.

Validation covers strict value/name bounds, case-insensitive inheritance and
collisions, mixed parameter locations, serialization, unsupported declarations,
credential/routing-header rejection, source-evidence tampering, saved-plan round
trips, escaped preview values and comparison/explanation behavior. An exported
Playwright API fixture verifies actual received headers and combined path/query
values. The real Docker Express fixture requires the version header across direct,
queued, private and quota-controlled runs, with and without Redis. Its authenticated
fixture additionally checks that public requests get no bearer token and private
requests receive both the synthetic version and execution credential, with private
values absent from saved evidence.
