# Guarded autobrr admissions

This optional application belongs to the existing Media Service. It creates no
Guest and changes no Terraform capacity. Role defaults keep it disabled.
The `media-01` inventory enables its container and private proxy access.
Neither setting activates admissions. It cannot guarantee upload credit.

## Approved pilot policy

The operator approved a 16,000,000,000-byte maximum release and a two-torrent
pilot after reviewing TorrentLeech's freeleech and hit-and-run rules.
The allocation is 40,000,000,000 bytes, with a 35,000,000,000-byte admission
ceiling and 5,000,000,000 bytes of physical headroom.
This replaces the original issue's 1 GB release maximum, 30 GB allocation,
and 25 GB admission ceiling. It does not activate downloads.
Do not infer freeleech from size. Require verified 100% freeleech metadata.

The guard admits no third torrent while two successful ratio torrents remain
in the client or durable history. Pending outcomes also block admissions.
Paused, stopped, incomplete, and completed torrents all occupy the pilot.
Removing a torrent does not reset the pilot. The one-grab-per-UTC-day rule
remains, so the two successful pilot grabs must occur on different calendar days.
Failed or abandoned additions can be resolved through the existing verified
cancellation procedure. They do not consume a successful pilot slot.
Reusing a successful pilot allocation requires a separately reviewed cleanup
and accounting procedure. No reclamation command or automatic cleanup exists.

The operator reports a Registered TorrentLeech account and confirms that autobrr
automation is permitted. The supplied rules require a tracker-recorded 1:1 ratio
or 240 hours of actual seeding after full completion. Partial downloads never
accrue seeding time. This is operator-provided evidence, not an independent
tracker check or evidence that these torrents have met their obligations.
Keep effective seed limits unlimited and cleanup manual.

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

Set `media_library_autobrr_enabled: true` only after that preparation.
The inventory records the approved official generic linux/amd64 digest.
Keep the setting consistent when applying both the application and backup exporter.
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

autobrr uses host networking to call the localhost admission webhook.
The webhook remains at `127.0.0.1:7475` and requires its independent token.
It has no proxy route or firewall exception.

The approved private page is `https://autobrr.idios`.
AdGuard resolves its name to `proxy-01` at `192.168.1.3`.
Nginx accepts LAN sources `192.168.1.0/24` and Tailscale sources
`100.64.0.0/10`, denies other sources, and forwards HTTPS request information.
autobrr keeps built-in login enabled and trusts only that proxy's address.
The existing local TLS certificate must cover `autobrr.idios` and be trusted
by the operator's browser. Do not replace TLS material without separate approval.

With `media_library_autobrr_proxy_enabled: true`, the UI binds to
`192.168.1.6:7474`. The Media Guest's INPUT chain permits only loopback traffic
and `192.168.1.3/32` to this port, then drops other sources.
DOCKER-USER does not protect a host-network listener.
The application playbook applies this firewall before restarting autobrr.
The firewall replaces only `MEDIA-AUTOBRR-INGRESS` in one filter-table transaction
with `iptables-restore --wait --noflush`. The installed UI restriction remains
effective until COMMIT publishes the complete replacement. Preparation failure
leaves the previous rules intact. A failed firewall command stops the application
update without publishing an empty or partial UI chain. Other chains and table policies
remain unchanged by this transaction.
On first installation, the script adds the INPUT jump only after the complete
restriction commits. autobrr must remain on localhost until the firewall step
succeeds. The application playbook preserves this order before enabling LAN access.
Host networking removes Docker network isolation for outbound access.

After separate approval for each command, apply from `ansible/` in this order:

```bash
ansible-playbook playbooks/media-applications.yml --limit media-01
ansible-playbook playbooks/proxy-nginx.yml --limit proxy-01
sh ./run-playbook.sh playbooks/adguard-dns.yml --limit adguard-01
```

The first command can restart changed Media applications.
The second validates and reloads all shared Nginx routes without ACME issuance.
The third uses external AdGuard credentials to reconcile managed DNS rewrites.
It does not install AdGuard, restore files, restart DNS, or change DHCP.
These commands do not configure the Service backup exporter.
Deploy that exporter separately before observation.
Its installer must keep `/usr/local/libexec` traversable with mode `0755`
because the non-root admission service executes its command there.
The exporter itself remains mode `0750`, and its backup directory remains
root-only with mode `0700`.

Open `https://autobrr.idios` and create the first account before tracker enrollment.
Keep built-in login enabled and use a unique password.
After approval, verify certificate names and trust, login enforcement, proxy
source restrictions, and denial of direct UI and webhook access from a LAN client.
Do not treat a successful page load as proof of all access controls.
qBittorrent's WebUI remains private.

For SSH-only access, set `media_library_autobrr_proxy_enabled: false` and apply
the application playbook after approval. This restores the UI's default
`127.0.0.1:7474` binding and removes the proxy's firewall allowance.
Remove the DNS record and Nginx route through their approved workflows as well.
The SSH-only access command is:

```bash
ssh -N -L 127.0.0.1:7474:127.0.0.1:7474 debian@192.168.1.6
```

In that mode, open `http://127.0.0.1:7474`.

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
| Maximum size | `16,000,000,000` bytes, decimal `16 GB`, not `16 GiB` |
| Pilot limit | Two successful ratio torrents, enforced by the admission guard |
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

The guard counts the full declared sizes of every ratio torrent regardless of
completion, pause, or stop state. It adds outstanding reservations and retained
logical file sizes under both `autobrr-ratio` and `cross-seeds`.
Filesystem entries deduplicate only by device and inode.

For completed torrents, the guard obtains authenticated qBittorrent file lists.
An exact supported final file path, matching logical length, and stable inode
establish overlap between a full client commitment and retained data.
The guard credits that inode once, even when it also has known cross-seed or
library hardlinks. Same-named copies with different inodes receive no credit.
Two active torrents keep their separate full commitments even if they share data.
Padding remains included in the full client commitment.

Unknown retained files and library-origin cross-seed files stay charged.
Incomplete data, temporary suffixes, and unsupported placement receive no overlap
credit. This can stop admissions before 35 GB until the first torrent completes.
Client disappearance retains its full historical commitment and never proves
that retained data was removed.
Reconciliation and admission decisions durably record previously unknown ratio torrents.

Two completed 16 GB torrents commit 32 GB, below the 35 GB ceiling, when no
additional retained data consumes the remainder.
The 40 GB allocation does not authorize use of the remaining Media disk.
The guard keeps 5 GB of physical free space after remaining download bytes and
new reservations. It does not reserve capacity against unrelated library downloads.
Keep disk monitoring active and review competing downloads before activation.

The guard scans the sibling `movies` and `tv` directories to account for known
library-import hardlinks. It does not charge unrelated library files.
The guard rejects symlinks, special files, inaccessible paths, nested mounts,
hardlinks outside downloads and those known library roots, invalid state, missing sizes, client errors, and
misplaced or recategorized ratio torrents. A filesystem scan cannot infer
ownership of arbitrary links moved outside the managed directories. Never move
ratio data or its hardlinks outside this layout. A Restore requires an operator
audit, not just an API request.
The guard rejects unavailable or malformed file metadata, unapproved download
paths, conflicting file sizes, and observed inventory changes during accounting.
It uses directory descriptors to avoid following substituted file-path symlinks.
Its admission lock does not stop qBittorrent or library imports from writing.
Repeated observations detect observed changes, not a globally atomic filesystem
snapshot. Do not move ratio data while admitting another torrent.

One shared `flock` serializes CLI decisions, webhook decisions, and Service
backup collection. State replacement and its parent directory are fsynced
before approval. Duplicate checks reject without another reservation. A pending
addition blocks all new candidates, even across calendar days. There is no
reservation expiry. A successful client observation records the addition and
occupies the current day's slot if its completion was delayed.

The pilot limit also blocks later calendar days once two successful additions
exist in client inventory or durable history. The daily count is an additional
restriction, not permission to download another torrent every day indefinitely.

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
