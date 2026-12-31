# TestAtlas design direction

TestAtlas is a QA workbench for tracing repository checks from source evidence to recorded outcomes. Its character is exact, composed and inspectable. The visual world is a test engineer's instrument desk: restrained controls, readable logs and clear observation states.

The two areas of emphasis are source citations and the outcome ledger. A monospaced repository/commit/attempt stamp connects those views. No decorative charts, invented results, marketing metrics or generated images are needed.

## Tokens

| Role | Value |
| --- | --- |
| Page | `#f7f8fa` |
| Surface | `#ffffff` |
| Raised surface | `#eef2f6` |
| Primary text | `#202733` |
| Secondary text | `#526072` |
| Hairline | `#dde2e8` |
| Accent | `#1d4ed8` |
| Interface | System UI sans, with Segoe UI/platform fallbacks |
| Identifiers and logs | System monospace, SFMono-Regular/Consolas/Liberation Mono |
| Text weights | 400–600 |
| Controls | 44px minimum height, 8px radius |
| Panels | 12px radius, 24px desktop padding |
| Spacing | Multiples of 4px; 8/16 within groups, 24/32 between groups |
| Desktop content | Fluid, capped at 1480–1520px |
| Operator navigation | 248px desktop, full-width navigation on mobile |

Fonts are deliberately platform-native and require no CDN, network request or additional license asset. Cobalt marks primary actions and selection. Passed/failed/blocked colors carry recorded meaning only. Static neutral surfaces replace the lavender intake wash; secondary actions use outlines and surface changes.

## Visual character refinement

A compact atlas/check seal gives the masthead a product identity. Authentication pairs an editorial introduction with a three-stage evidence-trail illustration: source, expectations, recorded outcomes. These are process labels, never fabricated result data. The form sits on a subtly raised white surface.

The signed-in workspace uses a two-column desktop composition: repository intake on the left and the real saved-plan library on the right. Repository cards expose suite/access badges, repository identity, the actual plan UUID and grouped actions. Source and execution open below in full-width dossiers with chapter rules, dark code excerpts and a distinct recorded-result ledger. Mobile stacks the same DOM workflow with wrapping controls and identifiers. No dashboard metrics, new navigation or network assets are introduced.

## Composition and behaviour

Authentication uses a focused two-column introduction/form composition. After successful identity verification, the `workspace-open` body class changes it into a fluid workspace. Logout and expired-session cleanup remove this class alongside the existing private DOM state. The account introduction retains product identity without taking half the signed-in screen.

Repository rows separate their identity from grouped actions. Source evidence uses restrained disclosure blocks and readable mono excerpts. Execution results include their attempt and commit identity, with secondary evidence/report controls. Feature order, control names, IDs, field validation, request-only credentials, ownership checks and API routes remain unchanged.

Implementation follows the Unslop pass order: spacing; neutral surfaces/accent; removal of decorative navigation glyphs; specific product copy; restrained sans/mono hierarchy; auth/workspace proportions; grouped actions and identity details; real source/result content as the visual emphasis; short color/border feedback only. Keyboard focus is cobalt with a 3px offset. Mobile layouts stack at 680/760px and preserve wrapping identifiers. Reduced-motion preferences retain the existing motion-off rule.

## Verification

Rebuild the committed account bundle with `node frontend/build.mjs`. Run Ruff formatting/lint and existing API/browser regression checks. Inspect login, signed-in desktop and 320px source-review renders; review focus and overflow before claiming visual acceptance. Source inspection and automated tests alone are not a substitute for that rendered review.

## Attribution

Design audit and pass methodology adapted from **Unslop by Damir Sokolovsky (@heydamir)**, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

Original: <https://github.com/heydamir/unslop> · reference revision `86c7e48a902b3ebab404a79489efdf16ae068773`.

Changes here derive the QA-workbench palette, typography, composition and components from TestAtlas's implemented workflows; the reference skill is not bundled or installed by this change.

## Personal plan inspection

The saved-plan library now opens a full-width inspection dossier using the same
sans/mono hierarchy and restrained surfaces. Whole-plan metadata counts precede
setup evidence and a searchable, paginated module list. Neutral/amber bars represent
saved not-run/blocked definitions only. Check definitions expand within their own
module; recorded execution results remain in the separate ledger. Mobile stacks the
filters, facts and counts, with wrapping source paths and capped code panes. Closing
restores focus to the plan card and clears the inspection DOM.
