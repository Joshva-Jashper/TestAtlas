# Reviewed OpenAPI path inputs

GET contracts can now declare bounded string or integer identifiers in whole path
segments, for example `/users/{id}`. Parameters inherit from the Path Item and
operation declarations override matching identities. Each placeholder needs a
required `in: path` declaration; unused declarations block compilation.

The supported profile uses `simple` serialization with `explode: false`.
Synthetic values follow the same bounded scalar constraints as query inputs:
enums, string lengths and inclusive numeric bounds. Defaults and examples are not
selected. Identifier values contain only ASCII letters, digits, underscores and
hyphens, at most 80 characters; at most eight values fit the 512-byte data budget.
Boolean/number schemas, references, formats, patterns, credential names, URL
punctuation, percent encoding, slashes and dot segments remain unsupported.

Analysis retains the source route and selected inputs. Compilation re-derives
values from the pinned evidence, rejects mismatches or redaction, and saves both
the original template and concrete request path. The review panel shows those
values before execution. Portable and hosted Playwright suites use the concrete
path and continue serializing query values separately. Run comparisons match the
template, then report changed identifiers as changed definitions.

A synthetic identifier may not exist. Failures therefore include an unconfirmed
synthetic-path-input hypothesis; a missing resource does not prove an application
defect. These checks do not create prerequisite data or discover real user IDs.
Use the existing reviewed API resource workflow profile for create/capture/check/
cleanup sequences.

Validation includes parameter inheritance and overrides, missing/extra declarations,
unsafe segment rejection, pinned evidence tampering, comparison and explanation,
a real exported Playwright request, and Docker Express execution with and without
Redis through direct and queued workers.
