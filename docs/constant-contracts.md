# Exact API response values

Reviewed OpenAPI response schemas can declare a scalar `const`:

```json
{
  "type": "object",
  "required": ["total"],
  "properties": {"total": {"type": "integer", "const": 42}}
}
```

The compiler turns the documented constant into a bounded singleton `enum` in the
reviewed plan. The example checks that `total` is present, is an integer and equals
42. A response containing 41 produces `$/total:enum`; missing values produce
`$/total:missing`. Actual response values are not added to assertion observations.
Portable exports and hosted execution use the same existing checker. The preview
shows the exact allowed value before compilation; the source excerpt and provenance
retain the original declaration.

The initial profile supports string, finite number, integer, boolean and null
constants with an explicit supported type. False, zero, the empty string and null
are preserved. Nullable scalars can require an exact null, but a missing required
property is still a failure. Object/array constants, implicit types and values
outside the existing scalar enum budgets are blocked. String constants must be
printable and at most 128 characters, with a 512-byte ASCII JSON budget; numeric
constants are finite and within ±1e12. Booleans do not count as numbers.

When both `enum` and `const` are declared, the whole enum must remain valid under
the existing profile and include the constant. Length/range rules must also permit
it. Conflicting or unsupported declarations block compilation rather than dropping
rules. Nested objects and array items share the existing depth/node budgets.

Changing a constant changes the test definition for execution comparisons. A
singleton enum and its equivalent constant share the same saved response shape;
no storage migration or runner format change is needed. Source provenance remains
specific to the reviewed contract.

An example or a successful response is not a constant declaration. TestAtlas does
not infer business values from those observations. The known-defect benchmark's
unasserted business-total miss remains visible because its original contract does
not declare that total. This feature checks explicit reviewed expectations, not
general business correctness.

Validation covers compilation previews, persistence, nullable values, conflicts,
definition comparisons and value-free failure paths. The exported Playwright API
fixture checks matching/wrong totals and exact nulls over real loopback HTTP. The
existing Express Docker fixture includes a nested constant in its reviewed schema.
