# Browse earlier saved runs

The **Runs & repositories** dashboard initially shows up to 50 newest saved plans.
Use **Older saved runs** to open the next page and **Back to latest runs** to return
to the newest page. Each run still opens its exact saved dashboard, including private
plans that require fresh credentials before another repository operation.

Search and status filters apply only to the displayed page. Following a page link
resets them; this is not a workspace-wide search. Metric counts describe only the
plans shown, using the latest execution observation per plan. They are not totals
for the entire workspace. An empty older page is labelled as the end of history,
not a new workspace. Browser Back can revisit an earlier page.

## Bounded owner API

`GET /api/v1/runs/page?limit=50&before=RUN_UUID` returns:

```json
{"items": [], "next_before": null}
```

`items` contains complete saved-plan objects, with at most 50 returned at once.
Omit `before` for the newest page, then pass `next_before` unchanged to continue.
A null cursor means there are no earlier rows in that observation. Limits are
1–50; the default is 50. The cursor is a saved run UUID, not an execution UUID.

Rows are ordered by their stored creation timestamp and run ID, both descending.
The cursor lookup and bounded page query share one PostgreSQL read transaction.
Timestamp ties use the ID; newer inserts do not shift the older page boundary.
Pages are separate observations, not a frozen workspace snapshot. Backdated inserts
or operator changes can affect later pages. Run IDs and timestamps must match their
stored payloads; inconsistent records are refused rather than skipped.

The existing `GET /api/v1/runs` retains its latest-50 list response for compatibility.
Baseline pickers retain their documented bounded lists and exact-ID fallback.
The new page route does not shadow individual run, asset or diagnostic routes.

## Access and recovery

All pages and APIs require the same single-owner authentication and private no-store
responses. Reading pages neither contacts GitHub/models/Docker nor creates runs,
queues work, changes execution results or repairs storage. Read-only PostgreSQL
connections prevent these new readers from recreating a removed database.
The creation-order index is provisioned only by normal store initialization.

Unknown cursors return 404 with guidance to return to the latest page. Malformed
IDs or invalid limits return 422. Inconsistent saved identities/timestamps return
409; unavailable database/schema reads return a fixed 503. Error messages do not
echo stored payloads, database paths or SQL exceptions. The HTML dashboard also
refuses an execution summary whose run/commit identity does not match its plan.

This adds browsing, not deletion, automatic retention, global search, total workspace
analytics or multi-user authorization. Supabase PostgreSQL is the application database.
