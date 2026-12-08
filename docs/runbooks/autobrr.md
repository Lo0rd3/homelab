# Guarded autobrr admissions

This optional application belongs to the existing Media Service. It creates no
Guest and changes no Terraform capacity. It is disabled in role defaults and
inventory. It cannot guarantee upload credit.

Every command against a Guest or Service in this procedure needs separate
operator approval. No deployment, tracker enrollment, credential provisioning,
48-hour observation, payload download, or Restore has been verified by the
offline implementation.

## Preparation and private access

The tracked image is `ghcr.io/autobrr/autobrr:v1.92.0`. Before enabling the
application, separately prepare and review its `linux/amd64` digest. Supply the
complete `v1.92.0@sha256:<64 lowercase hexadecimal characters>` image through
`media_library_autobrr_image`. The role refuses an enabled application without
that digest, even for preparation-only runs. Offline validation never resolves
the digest or installs dependencies.

Set `media_library_autobrr_enabled: true` only after that preparation. Keep the
setting consistent when applying both the application and backup exporter.
Provision `/etc/media-autobrr/auth.json` outside Git with these keys:

```json
{
  "username": "<existing qBittorrent username>",
  "password": "<existing qBittorrent password>",
  "webhook_token": "<independent random 64-character lowercase hexadecimal token>"
}
```

Use `root:1000` and mode `0640`. Prepare its parent directory as `root:1000`
with mode `0750`. The role manages the same directory permissions. Do not
relax the existing root-only `/etc/media` directory. Use the configured
application group if it differs. Do not put credentials in command arguments, screenshots, issue
comments, or raw API output. Do not disable qBittorrent authentication.

Apply the focused application entrypoint described in
[Media Service operations](media-01.md#application-updates-on-a-configured-guest). Apply the backup
exporter separately through the approved platform procedure before observation.
The application entrypoint does not run backups or Media retention.

autobrr uses host networking to call the localhost admission webhook without a
new Guest-facing port. Its configuration binds the UI to `127.0.0.1:7474`.
The webhook binds to `127.0.0.1:7475` and requires its independent token.
Neither endpoint has a DNS entry, proxy route, or firewall exception. Do not
change those bindings. Host networking removes Docker network isolation for
autobrr's outbound access; it does not authorize another listening endpoint.

After approval, use an SSH tunnel through the existing authenticated Guest
access path:

```bash
ssh -N -L 127.0.0.1:7474:127.0.0.1:7474 debian@192.168.1.6
```

Open `http://127.0.0.1:7474` on the operator machine. Create the first account
before tracker enrollment. Keep built-in login enabled and use a unique
password. Verify unauthenticated access requires login, and verify both ports
are unreachable from another LAN client. qBittorrent's WebUI remains private.

The role protects autobrr configuration and logs under
`/srv/media-config/autobrr` with directory mode `0700` and application identity
`1000:1000`. The Docker container sets umask `077`, writes logs under
`/config/logs`, and disables Docker log capture. Treat those files and the
database as secrets. The admission command prints only fixed reasons, hashes,
dates, statuses, and byte counts.

## Test-only observation

Do not enroll a tracker until the operator confirms TorrentLeech permits this
automation. Confirm its current hit-and-run rules and the reported minimum
240 hours of actual seeding. Download time and paused time do not satisfy that
requirement. Confirm how freeleech expiry affects accounting.

In the autobrr interface, create one narrow filter for an operator-selected
authorized release family. Review every setting against
`/etc/media-autobrr/filter-policy.json`, which is a checklist, not an API import:

| Setting | Required value |
| --- | --- |
| Indexer | Only TorrentLeech, identifier `torrentleech` |
| Announce types | Only `NEW` |
| Release selection | An explicit narrow title or release-family constraint |
| Freeleech | Required |
| Freeleech percent | Exactly `100` |
| Maximum size | `1,000,000,000` bytes, decimal `1 GB`, not `1 GiB` |
| Maximum downloads | `1` per local calendar day, not a rolling period |
| Timezone | `Etc/UTC` by default, matching `media_library_timezone` |
| Initial action | Only `Test` |
| External admission webhook | Disabled during Test-only observation |

Place existing library filters above this filter. Do not create a second
unguarded download action or a fallback ratio filter. Verify actual TorrentLeech
metadata for representative matches and rejections. An announce word alone is
not proof of the tracker's accounting. Unknown, malformed, partial, or absent
freeleech metadata must never authorize a download.

Define this helper in the approved Guest operator terminal:

```bash
admission() {
  sudo -u '#1000' -g '#1000' /usr/local/libexec/homelab-autobrr-admission \
    --config /etc/media-autobrr/admission.json "$@"
}
admission init
admission observe
```

`init` works only when no admission state exists. Never use it to replace lost
or corrupt state. Review Test-only results for at least 48 hours after `observe`.
There is no timer that activates downloads. Ansible does not create filters,
write autobrr's internal database, initialize admission state, or activate it.

If observation began before command preparation, the operator can attest its
actual start with `observe --since <ISO-8601 timestamp with timezone>
--confirm-test-only`. Retain the supporting Test history. This flag is an
operator attestation, not automatic evidence of observation. Do not backdate
observation without evidence. A configuration update never supplies this flag.

## Paused integration test and activation

Obtain separate approval after reviewing the observation evidence. First disable
the filter while configuring the download action.

1. Create category `autobrr-ratio` in qBittorrent. Set its save path to
   `/data/downloads/autobrr-ratio`. Set the action's incomplete path to
   `/data/downloads/autobrr-ratio/.incomplete`. Disable Automatic Torrent
   Management for this action so category management cannot relocate it.
2. Do not register this category with Sonarr or Radarr. Do not expose its
   directory to Jellyfin. Keep the cross-seed category, paths, and completion
   hook unchanged.
3. Review existing qBittorrent global ratio, seed-time, and inactive-seed-time
   limits, queueing, and per-torrent limits. Activation requires effective
   unlimited seeding for these torrents. A category does not prove a seed-limit
   override exists. autobrr's empty limit fields do not prove unlimited seeding.
   The integration changes no global preferences. If inherited caps could stop
   a torrent early, keep activation blocked and request a separate policy change.
4. Configure one qBittorrent action using the existing authenticated client at
   `http://192.168.1.6:8086`. Replace `Test` with that action. Initially set
   `Add paused` on. Keep client-rule bypass, hash-check skipping, queue priority,
   stalled-torrent deletion, and automatic removal off. Do not set a ten-day
   stop rule or positive ratio/time caps.
5. Enable one external webhook, `POST http://127.0.0.1:7475/check`. Set expected
   HTTP status to `200`, `On Error` to `Reject`, and maximum attempts to `1`.
   Leave retry statuses empty. Set the private header
   `X-Admission-Token=<token from the protected authentication file>` in the UI.
   Paste `/etc/media-autobrr/webhook.json` into its Data field without editing
   its Go macros. Do not paste credentials into that payload.
6. The payload's `announce_type` is the literal `NEW` because v1.92.0 exposes no
   AnnounceType macro. The upstream filter must restrict announce types to NEW.
   The other fields use actual release macros. `TorrentHash` makes v1.92.0 fetch
   and parse the torrent metadata before admission, so the guard checks its full
   size and stable hash. This fetch is not a payload download.
7. Audit client inventory, retained files, autobrr history, and pending actions.
   Then run `admission reconcile --confirm-inventory`. It leaves admissions
   inactive. Run `admission activate --confirm-policy` only after the policy
   review and 48-hour observation pass. Enable the filter for one approved,
   authorized paused integration-test torrent.
8. Inspect the resulting torrent before starting it. Verify category, final and
   incomplete paths, full size, private tracker, hash check, effective unlimited
   ratio/time limits, and unchanged library behavior. Record the evidence
   without secrets. Do not start a failed placement test.
9. After separate approval, start that torrent. Only then change `Add paused`
   for subsequent automatic grabs. The integration test occupies its calendar
   day's slot. Confirm actual seeding progress and tracker accounting during
   the pilot. At least 240 hours of actual seeding remain an operator obligation.

Do not leave the webhook enabled on a Test action. It reserves real capacity
before the action runs. A Test action cannot complete that reservation.

## Admission accounting and diagnostics

`admission status` queries authenticated qBittorrent and scans the download
filesystem. A successful response is not a live health or tracker-compliance
certificate. The command returns a nonzero status on uncertain input. The
webhook returns `403` for rejection and `200` only after a durable reservation.

The guard counts full declared sizes of every ratio torrent regardless of
completion, pause, or stop state. It adds outstanding reservations and retained
logical file sizes under both `autobrr-ratio` and `cross-seeds`. It deduplicates
filesystem entries only by device and inode. It charges every cross-seed file,
even a library-origin file. It also retains the full historical commitment of
an added torrent after that torrent leaves the client. Reconciliation and
admission decisions record previously unknown ratio torrents in durable history.

This deliberately overcounts client payload also present on disk. It stops
before 25 GB and can stop well before that ceiling. The 30 GB allocation does
not authorize use of the remaining Media disk. The guard keeps 5 GB of physical
free space after remaining download bytes and new reservations. It does not
reserve capacity against unrelated library downloads on the shared filesystem.
Keep disk monitoring active and review competing downloads before activation.

The guard scans the sibling `movies` and `tv` directories to account for known
library-import hardlinks. It does not charge unrelated library files.
The guard rejects symlinks, special files, inaccessible paths, nested mounts,
hardlinks outside downloads and those known library roots, invalid state, missing sizes, client errors, and
misplaced or recategorized ratio torrents. A filesystem scan cannot infer
ownership of arbitrary links moved outside the managed directories. Never move
ratio data or its hardlinks outside this layout. A Restore requires an operator
audit, not just an API request.

One shared `flock` serializes CLI decisions, webhook decisions, and Service
backup collection. State replacement and its parent directory are fsynced
before approval. Duplicate checks reject without another reservation. A pending
addition blocks all new candidates, even across calendar days. There is no
reservation expiry. A successful client observation records the addition and
occupies the current day's slot if its completion was delayed.

If an action failed or was abandoned, disable the filter and admissions. Cancel
all pending actions and retries, verify the hash is absent from the client,
and examine autobrr's action history before releasing its reservation:

```bash
admission disable
admission resolve --hash <40-character lowercase infohash> --outcome failed \
  --confirm-action-disabled
admission reconcile --confirm-inventory
```

Use `--outcome abandoned` only after the same checks. The attestation is the
operator's evidence that no delayed action can add the torrent. Client absence
alone is insufficient. The command preserves a tombstone that rejects the same
hash later. Re-enable admissions only through `activate --confirm-policy`.

No command deletes, pauses, stops, or removes an existing torrent. Disabling
the autobrr filter and running `admission disable` stops new approvals while
existing torrents keep seeding. Stop the autobrr Docker container as well if a
previously approved action is still pending. Do not stop qBittorrent.

Cleanup remains manual and needs separate approval after tracker obligations
are met. Removing originals does not free hardlinked blocks. The guard does
not release historical added commitments, even after manual cleanup. Do not
edit its state or reinitialize it to reclaim budget. Reclaiming that conservative
history requires a separately reviewed procedure.

## Service backup and Restore

The existing exporter stops both Media Compose projects before copying autobrr's
whole configuration directory, SQLite database, and WAL files. It also takes the
admission lock before stopping them and holds it through archive streaming.
The source selection includes `/srv/media-config/autobrr`,
`/srv/media-config/autobrr-admission`, and `/etc/media-autobrr/admission.json`.
They are required when autobrr is enabled and still copied when present after
disabling it. Central Restic encrypts the Service backup in B2. Media payload
and external admission credentials remain excluded.

Before a Restore, disable autobrr and stop `media-autobrr-admission.service`.
Restore both the autobrr configuration and admission directory from the same
Service backup. Restore the rest of the Media Service through
[manual recovery](manual-recovery.md). Supply external credentials separately.
Restore application ownership `1000:1000`, directory modes `0700`, file modes
`0600`, and root ownership with group `1000` and mode `0640` on the admission
policy and authentication files. Check SQLite with `PRAGMA integrity_check`
while autobrr is stopped. Never copy only a running SQLite database file.

The runtime approval under `/run/media-autobrr` is not backed up. A service
restart removes it. A changed restored state also invalidates its fingerprint.
Keep the filter disabled. Start only the admission listener for reconciliation.
Audit qBittorrent's full inventory, autobrr history since the backup, pending
actions, the ratio directory, cross-seed hardlinks, and any moved payload.
Account for additions that occurred after the backup before confirming inventory.

For a known successful grab missing from restored history, add its commitment:

```bash
admission recover --hash <40-character lowercase infohash> --size <full-bytes> \
  --confirm-history
```

This command requires inactive admissions. It only adds historical commitment
and occupies today's slot. It never frees capacity. Leave unknown outcomes
reserved. If history or retained-data ownership cannot be established, do not
resume admissions. Do not assume restored timestamps or absent client entries
prove a download failed.

Run `reconcile --confirm-inventory`, review its byte summary, then obtain approval
before `activate --confirm-policy` and re-enabling the filter. Reconciliation
never activates downloads. Test a Service backup and Restore in an isolated
environment before relying on recovery. Offline tests do not establish B2
backup success, SQLite recovery, or tracker compliance.

## Offline checks

Use the prepared pinned controller, without fetching dependencies:

```bash
ansible-playbook playbooks/media-applications.yml --syntax-check
ansible-playbook playbooks/media.yml --syntax-check
python -m unittest discover -s tests -v
```

The tests cover rendered optional-service policy, private bindings, unchanged
application scope, persistent-mount coverage, and the real admission command
against temporary files and a local client fixture. They do not prove the
prepared image, live metadata, seed policy, paused placement, authentication,
actual upload credit, or Service backup recovery.
