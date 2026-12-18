# Reviewed nullable API response contracts

TestAtlas can compile two bounded forms of nullable response schemas:

```json
{"type":"string","nullable":true,"minLength":2}
```

```json
{"type":["string","null"],"minLength":2}
```

Both normalize to one concrete response shape with `nullable: true`. The union can
list null first or last. The first form follows the OpenAPI nullable flag; the
second supports a concrete JSON type plus null. See the
[OpenAPI 3.0.3 nullable definition](https://spec.openapis.org/oas/v3.0.3.html#schema-object)
and [JSON Schema type reference](https://json-schema.org/understanding-json-schema/reference/type).
This is a compatibility profile, not general union/composition evaluation or full
version-specific OpenAPI validation.

## Meaning and supported profile

Nullable permits an explicit JSON `null` where the declared concrete type would
otherwise apply. It does not make an object member optional. For example:

```json
{
  "type":"object",
  "required":["note"],
  "properties":{"note":{"type":["string","null"]}}
}
```

`{"note":null}` is accepted; `{}` still fails `$/note:missing`. A null root object
is accepted only if that root itself is nullable. An empty HTTP body or invalid JSON
is not an explicit null and still fails JSON parsing/content checks.

- Supported concrete types are object, array, string, integer, number and boolean.
- `nullable` must be a strict boolean. Explicit false preserves non-nullable behavior.
- A type union must contain exactly one supported concrete type and one distinct
  `"null"`. Multi-type unions, oneOf/anyOf/allOf and references remain unsupported.
- A null union paired with `nullable: false` is rejected as contradictory.
- Existing `{"type":"null"}` shapes remain supported. A null-only shape cannot
  additionally declare a nullable flag in this profile.
- A nullable flag still requires an explicit supported concrete type. Null flags,
  strings/numbers in place of booleans, unknown types and duplicate union members
  fail compilation. Saved shapes enforce the normalized type and strict flag.

For non-null values, every existing type, enum, scalar bound, item/object and
required-property rule still applies. Type-specific bounds do not apply to a null
value. Enum membership does: if a scalar enum is present, it must explicitly include
null to accept it. A nullable string with `enum: ["ready"]` rejects null with `$:enum`;
`enum: ["ready", null]` permits it. Nullable numeric enums keep decimal comparisons
for non-null choices. Enum null choices require nullable or the existing null-only
type. Object/array enums remain unsupported.

Contradictory concrete-branch constraints remain unsupported even if a null branch
would be possible. The compiler does not silently turn an inconsistent typed schema
into a null-only check. The existing four-level/40-node schema budget, scalar budgets
and 64 KiB response-body cap continue to apply.

## Review, execution and evidence

The normalized nullable shape is shown in compilation review and saved in the
compiled plan. Exported and hosted Playwright suites use the same checker. Required
object keys are checked before their present child values are validated. Array item
schemas may themselves be nullable independently of the array container.

Failure observations use the existing reviewed JSON paths and rule names, such as
`$/note:missing`, `$/items/1:expected_string` or `$:enum`. Response values and unexpected
keys are not added to these messages. Failure explanations cite these observations
without declaring a confirmed application defect. A nullable-rule change affects
execution comparison definitions; omitted flags keep legacy serialization unchanged,
and explicit false is preserved. The two accepted nullable notations normalize to
the same response shape.

Validation includes root/nested nulls, all concrete types, required-versus-optional
fields, enum membership, decimal numeric choices, non-null constraints, strict saved
models, invalid unions, persistence, review and comparison/explanation behavior.
Real exported Playwright requests check valid responses and isolated failures,
including an empty body and privacy of observations/assertion output. The real
Docker Express fixture returns a required null field inside each result item and
validates it across direct, queued, private and quota-controlled runs, with and
without Redis. Authentication and input-parameter profiles are unchanged.
