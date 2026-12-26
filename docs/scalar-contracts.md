# Reviewed API scalar response constraints

The OpenAPI response compiler accepts additional explicit scalar rules, including
inside object properties and array items:

```json
{
  "type": "object",
  "required": ["state", "quantity"],
  "properties": {
    "state": {"type": "string", "enum": ["ready", "done"], "minLength": 4, "maxLength": 5},
    "quantity": {"type": "integer", "minimum": 1, "maximum": 100}
  }
}
```

Supported constraints:

- `const`: one explicit scalar value, normalized to a singleton enum with the same
  budgets. See [exact API response values](constant-contracts.md) for nullable
  constants and declarations combining enum, length and range constraints.
- `enum`: one to sixteen unique scalar choices, each matching the declared string,
  number, integer, boolean or null type. String choices are printable, at most 128
  characters; numeric choices are finite and within ±1e12. The ASCII-serialized
  choices fit a 512-byte budget. Integer schemas accept mathematically integral
  numeric choices, including `1.0`; booleans remain distinct from numbers.
- `minLength`/`maxLength`: inclusive integer string length bounds from 0 to 10000,
  measured in Unicode code points. Zero and the empty string retain their meaning.
- `minimum`/`maximum`: inclusive finite numeric bounds within ±1e12 on number and
  integer schemas. Bounds must be ordered; integer intervals must contain an integer.

For the supported profile, every enum choice must satisfy any declared length or
numeric bounds. Invalid types, duplicates, null constraint declarations, non-finite
numbers, oversized rules or inconsistent combinations block compilation. Patterns,
formats, exclusive bounds, `multipleOf`, unions and composition remain unsupported.
Enum constraints on objects or arrays are also unsupported. Unknown constraints
are rejected rather than silently discarded.

The shared portable/hosted Playwright checker checks type first, enum membership
second, then applicable bounds. Decimal parsing and decimal numeric comparisons
avoid binary-float mismatches for values such as `0.1`. Failure observations contain
a JSON path and rule, such as `$/state:enum`, `$/items/2/label:max_length` or
`$/quantity:minimum`; response bodies and failing values are not saved or printed.
The saved reviewed schema does contain its documented enum choices and bounds.

Pinned evidence, explicit review, redaction, the 40-node/four-level schema budget
and 64 KiB response validation limit continue to apply. No model call is needed.
Adding or changing a scalar rule changes the test definition for comparisons.
Legacy schemas serialize identically when these rules are absent. A mismatch is
an observed contract failure, not a confirmed root cause or application defect.

Validation covers exact boundary behavior, decimal enum membership, Unicode and
empty strings, boolean/number distinctions, nested arrays, invalid schemas, legacy
serialization, persistence, comparisons and evidence explanations. The exported
Playwright fixture checks both valid responses and isolated enum/length/range
failures. The Docker Express fixture validates scalar rules through direct and
queued executions, with and without Redis.
