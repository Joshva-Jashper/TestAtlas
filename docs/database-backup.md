# PostgreSQL workspace backups

The backup CLI exports one owner's complete application state to a private JSON snapshot. It includes evidence bytes (base64), queue state, leases, retention history and revocable link metadata. It does not include Auth users, database credentials, signing keys or other owners' rows. Use Supabase platform backups for whole-project disaster recovery.

Stop the API and all workers for that owner before creating or restoring a snapshot. Configure the normal private Supabase settings; passwords never belong in arguments.

```sh
python -m testatlas.backup create --owner-id AUTH_USER_UUID --file /private/backups/workspace.json --workers-stopped
python -m testatlas.backup verify --file /private/backups/workspace.json
python -m testatlas.backup restore --owner-id EMPTY_DESTINATION_AUTH_USER_UUID --file /private/backups/workspace.json --workers-stopped --expected-sha256 REVIEWED_SHA256
```

Creation reads a consistent, read-only PostgreSQL snapshot. Publication creates a mode-0600 file atomically without replacing an existing file and requires a private destination directory. Verification rejects symlinks, public files, unsupported formats and oversized snapshots. The default deadline is 60 seconds.

Restore requires the reviewed checksum and an existing Auth destination user with no runtime rows. All inserts occur in one owner-scoped transaction and roll back on a schema or row error. Restored rows belong to the selected destination owner, never to an owner supplied by the snapshot. No worker is started or lease released. Pending jobs and held leases require operator review before consumers resume.

Rotate artifact-link signing keys during recovery when previously issued capabilities must be invalidated. Test restored evidence and cross-user isolation before restarting workers. Logical evidence purges do not erase old backups or guarantee immediate removal of historical PostgreSQL page versions; backup retention is managed separately.
