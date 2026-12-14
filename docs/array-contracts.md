# Reviewed JSON array responses

The OpenAPI response compiler accepts homogeneous array item schemas. For example:

```json
{
  "type": "array",
  "minItems": 1,
  "maxItems": 100,
  "items": {
    "type": "object",
    "required": ["id"],
    "properties": {"id": {"type": "integer"}}
  }
}
```

Both root lists and lists nested in objects or other arrays are supported. Every
item is validated, including later entries; the checker does not sample. A bad
third entry reports `$/2/id:expected_integer`. Nested lists retain their property
path, for example `$/items/2/id:missing`. JSON Pointer escaping applies to property
names. Failure evidence records the path and check, not response values or bodies.

`minItems` and `maxItems` are independently optional inclusive integer bounds in
0..1000, with minimum no greater than maximum. Empty arrays satisfy an item schema
unless a positive minimum is declared. Arrays without `items` retain their former
type-only behavior; adding length bounds alone does not assert item types. There
is no implicit maximum of 1000 for unbounded response lists. The 64 KiB response
validation limit still applies.

Only one explicit supported schema can appear in `items`. Boolean/tuple schemas,
references, formats, unions, composition, `prefixItems`, `contains`, `uniqueItems`
and other unsupported constraints block compilation instead of being discarded.
Array properties and constraints on non-array types are rejected. The existing
40-node and four-edge depth limits count array-item edges as well as object
properties, both during compilation and saved-shape validation.

The review panel shows the exact saved shape. Exported and hosted suites use the
same platform-owned checker. Saved-plan serialization remains unchanged for
legacy shapes; adding an item schema or bound changes the test definition for
execution comparisons. Existing evidence, authentication and isolated execution
boundaries apply unchanged. A shape mismatch is an observation, not a confirmed
application defect.

Verification covers exact item/type/required/length failures, escaped paths,
empty and nested lists, full-list validation, unsupported schema rejection,
depth/node limits, legacy serialization, persistence and comparisons. A real
exported Playwright suite checks successful and failing list responses; the
isolated Express fixture checks nested items and bounds through direct/queued
execution with and without Redis.
