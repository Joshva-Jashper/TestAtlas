# Reviewed API object response contracts

Reviewed OpenAPI JSON responses can now declare whether object fields are closed
and how many direct properties an object may contain:

```json
{
  "type": "object",
  "additionalProperties": false,
  "minProperties": 1,
  "maxProperties": 2,
  "required": ["id"],
  "properties": {
    "id": {"type": "integer"},
    "state": {"type": "string"}
  }
}
```

This accepts `{"id":1}` and `{"id":1,"state":"ready"}`; a response with an
undeclared field fails the selected contract. These rules also work in nested
objects and objects inside arrays. The general keyword semantics are described in
the [JSON Schema object reference](https://json-schema.org/understanding-json-schema/reference/object).

## Supported profile

- `additionalProperties` accepts only the booleans `false` and `true`. False rejects
  undeclared direct keys. True explicitly permits them; omitting the rule preserves
  the existing open-object behavior. Declared properties remain type checked when
  present in either case.
- `minProperties` and `maxProperties` are inclusive integer bounds from 0 to 1000.
  They count all direct members, including undeclared members when extras are
  permitted. Counts do not recurse into child objects.
- Bounds must be ordered. A maximum smaller than the number of required declared
  names is rejected. A closed object's minimum cannot exceed its declared property
  count. Required names still must uniquely reference declared properties.
- Empty closed objects and zero bounds are supported. Optional declared members
  may be absent unless required or needed to meet an explicit minimum count.

Strings/numbers in place of booleans, boolean/fractional/string bounds, null rules,
negative/oversized bounds and these inconsistent combinations block compilation.
Saved response-shape validation enforces the same boundary, including strict input
types. Schema-valued `additionalProperties`, pattern properties, property-name
schemas, unevaluated properties, references and composition remain unsupported;
they are rejected before execution rather than silently discarded.

## Execution and evidence

The exported and hosted Playwright suites use the same platform-owned checker.
After verifying the object type, it checks property counts, unexpected members,
required members and then declared child shapes. Child checks keep the existing
schema depth/node limits and the 64 KiB response-body validation cap.

Failures report the reviewed object path plus a fixed rule, for example
`$:additional_properties`, `$:min_properties`, `$:max_properties` or
`$/items/1:additional_properties`. An unexpected key is **not** appended to the
path, since response-provided keys can themselves contain private data. Neither
response values nor unknown property names appear in the generated assertion
message or structured observation. Nested reviewed property names retain JSON
Pointer escaping; these names already belong to the reviewed schema.

The existing status/shape observations, evidence store, authenticated downloads
and failure explanations apply. A recorded contract mismatch is an observation,
not a confirmed application defect. Adding or changing an object rule changes the
test definition used for execution comparisons. Legacy saved shapes serialize
identically when all new rules are absent; explicit false/zero values are preserved.

Validation covers inclusive and zero boundaries, required/optional members, empty
objects, open/closed behavior, nested arrays, escaped paths, strict saved-schema
validation, unsupported rules, persistence, comparisons and explanations. A real
exported Playwright API suite checks valid responses and isolated rule failures,
including privacy checks on stdout and observations. The real Docker Express
fixture validates closed/count-bounded root and nested item objects through its
existing direct, queued, private and quota-controlled execution variants, with and
without Redis.
