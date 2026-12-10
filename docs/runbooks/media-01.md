# Media Service

`media-01` is a Debian 12 VM with Docker at `192.168.1.6`. It runs Jellyfin,
Seerr, Sonarr, Radarr, Prowlarr, Bazarr, qBittorrent, and cross-seed. Byparr
solves Cloudflare challenges for Prowlarr and publishes no host port. Nginx
provides the private HTTPS routes:

- `https://jellyfin.idios` for playback
- `https://requests.idios` for media requests
- `https://sonarr.idios`, `https://radarr.idios`, `https://prowlarr.idios`,
  `https://bazarr.idios`, and
  `https://qbittorrent.idios` for administration

Terraform assigns VM ID 102, four virtual CPU cores, 12 GiB of RAM, a 32 GiB
system disk, and a separate media disk on the Proxmox `media` datastore. The
tracked Terraform example requests a 100 GiB media disk. This example allocation
does not state the physical datastore capacity.

The Guest receives the approved Intel GPU through the
`media-intel-uhd-630` Proxmox PCI mapping. Follow
`docs/runbooks/proxmox-gpu-passthrough.md` before applying that attachment.

## Private access model

The Docker services bind to the Guest's private address, `192.168.1.6`. AdGuard
resolves the `.idios` names to the private proxy address, `192.168.1.3`. The
proxy has no public address in tracked configuration. The administration
routes accept LAN and Tailscale clients and use each application's own login.
The Guest firewall allows the proxy to reach published service ports. Seerr has
a fixed internal address and can reach only the Radarr and Sonarr API ports.
An explicit Jellyfin HTTP exception permits the TCL TV at `192.168.1.96` to reach
only `192.168.1.6:8096`. Other direct requests to published service ports are
dropped. Its systemd unit
installs these rules before Docker starts. Byparr has no published port and
shares a dedicated Docker network only with Prowlarr.

Do not create public DNS records, router port forwards, or public proxy routes
for these names. Tailscale clients reach the same private proxy through the
advertised `192.168.1.0/24` subnet route and split DNS.

## Seerr Docker address collision recovery

The `media_default` network uses subnet `172.19.0.0/16`. Seerr keeps
`172.19.0.2` because the firewall permits that source address to reach the
Sonarr and Radarr APIs. Dynamic allocations, including Jellyfin's address,
use only `172.19.128.0/17`.

Older networks without this dynamic pool can assign `172.19.0.2` to Jellyfin
after a Guest reboot. Seerr then fails with `Address already in use`, and
`https://requests.idios` returns HTTP 502. A Docker container restart does not
update the existing network's address pool.

Obtain approval before this recovery. It removes and recreates the `media`
Docker containers and network and briefly interrupts Jellyfin playback and Seerr
requests. It preserves the bind-mounted application data under `/var/lib/media`
and the media files under `/srv/media`. Do not delete these directories, use
volume-removal options, or prune Docker resources.

1. Review the pending Media Service playbook changes and run its offline
   checks. Confirm a recent usable Service backup and choose a maintenance
   window that does not overlap the central backup or media retention runs.
2. On `media-01`, inspect the network:

   ```bash
   sudo docker network inspect media_default \
     --format 'IPAM={{json .IPAM.Config}} Containers={{json .Containers}}'
   ```

   Stop if any Docker container other than Jellyfin and Seerr is attached.
   Investigate it before removing the network.
3. On `media-01`, remove the affected Docker containers and network:

   ```bash
   sudo docker compose -f /opt/compose/media/compose.yml -p media down
   sudo docker network ls --filter name='^media_default$'
   ```

   Confirm `media_default` is absent before proceeding. If Docker cannot remove
   it, inspect the remaining attachments. Do not force-disconnect unknown
   Docker containers.
4. From the controller's `ansible/` directory, apply the corrected configuration:

   ```bash
   ansible-playbook playbooks/media.yml --limit media-01
   ```

   The playbook renders the restricted dynamic pool and recreates the network
   and Docker containers. If it fails, keep the bind-mounted data intact,
   resolve the reported error, and rerun the playbook. Do not start the old Compose
   definition without the restricted pool.
5. On `media-01`, verify Docker container health and network addresses:

   ```bash
   sudo docker compose -f /opt/compose/media/compose.yml -p media ps
   sudo docker network inspect media_default \
     --format 'IPAM={{json .IPAM.Config}} Containers={{json .Containers}}'
   ```

   Both Docker containers must be healthy. Confirm `IPRange` is `172.19.128.0/17`,
   Seerr has `172.19.0.2`, and Jellyfin has a distinct address within the dynamic
   pool.
6. From a client with local certificate trust, verify the requests route:

   ```bash
   curl --silent --show-error --fail --location --max-time 10 \
     --output /dev/null --write-out 'HTTP %{http_code}\n' \
     https://requests.idios
   ```

   Require HTTP 200 and exit code zero. Confirm Jellyfin playback and Seerr's
   Sonarr and Radarr integration tests pass.
7. Obtain approval for a Guest reboot. After the reboot, repeat the Docker container
   health checks, network inspection, and HTTPS, playback, and integration checks.
   Do not consider the issue resolved until both Docker containers start with
   distinct addresses after reboot.

## Operator-managed data and secrets

Ansible creates these paths:

- `/opt/compose/media` for the generated Compose file
- `/opt/compose/media-library` for the Sonarr and Radarr Compose file
- `/var/lib/media/jellyfin` for Jellyfin configuration and cache
- `/var/lib/media/seerr` for Seerr configuration
- `/srv/media-config` for Sonarr, Radarr, Prowlarr, Bazarr, and
  qBittorrent configuration
- `/srv/media` for the media filesystem
- `/etc/media/secrets.env` for the Jellyfin, Sonarr, and Radarr API keys
- `/var/lib/node_exporter/textfile_collector` for Media Service metrics

Provision `/etc/media/secrets.env` on the guest outside Git. Set `root:root`
ownership and mode `0600`. Ansible checks these permissions but does not
populate the file. The Sonarr and Radarr keys enter only their applicable
services. Jellyfin and Seerr do not receive these keys. The retention service
reads the Jellyfin, Sonarr, and Radarr keys from this file. Application data is
Operator-managed data.

Byparr is stateless. It has no configuration directory, no tracked secret, and
no backup source.

Seerr runs as UID 1000, so Ansible owns `/var/lib/media/seerr/config` as UID and
GID 1000. The playbook does not partition, format, or mount the separate media
disk. Confirm the disk identity before formatting it or adding media. It installs
the Debian kernel package and reboots the Guest when needed to provide the Intel
DRM driver for the passed-through GPU.

## Approval before host or Service commands

Obtain operator approval before every command against a host or Service.
This includes read-only diagnostics, SSH, HTTP requests, DNS queries, Docker
inspection, and Ansible check mode. An approved apply does not approve later
diagnostics. The command examples below are procedures, not authorization.
Offline syntax checks and repository tests do not contact managed infrastructure.

Before execution, present the following for each command:

- The target hosts and Services, with their addresses.
- The exact command, working directory, inventory, reviewed commit, and any
  external variable file paths. Do not include secret values.
- The expected configuration changes and the permitted output fields for
  diagnostics.
- The restart risk and expected interruption.
- The data impact, including application database migrations and the rollback
  plan. Confirm an appropriate Service backup through separately approved
  commands before an update that needs one.

The operator must approve each command before it runs. The operator can approve
an enumerated sequence only when that approval explicitly covers each command.
Stop on an unexpected result. Additional hosts, commands, variable overrides,
DNS or proxy changes, reboots, or data operations require renewed approval.
Do not use a broader playbook or skip validation to work around a failed update.
Do not print full application settings or credentials during diagnostics.

## Application updates on a configured Guest

Use the tracked `media-applications.yml` entrypoint for steady-state application
updates. Do not create a temporary deployment playbook or use
`site.yml --limit media-01` for this scope.

The Guest must already have Docker and the Compose plugin, the dedicated
filesystem mounted at `/srv/media`, the working GPU device, and protected runtime
API secrets. This entrypoint does not prepare those prerequisites.

From `ansible/`, check the selected tasks offline:

```bash
ansible-playbook playbooks/media-applications.yml --syntax-check
ansible-playbook playbooks/media-applications.yml --list-tasks --limit media-01
```

After approval for this exact command, run from `ansible/`:

```bash
ansible-playbook playbooks/media-applications.yml --limit media-01
```

The target is `media-01` at `192.168.1.6`. The command updates the two managed
Compose definitions, Jellyfin Web configuration, application directories and
permissions, runtime secret file permissions, library bootstrap and policy, and
the application firewall scripts and units. It validates both rendered Compose
projects before either application update. It applies pending firewall handlers
before application updates, waits for Compose startup, applies the Sonarr and
Radarr policy, and then checks Jellyfin and Seerr HTTP health on the Guest.

Docker can pull the configured images and recreate changed applications. Expect
playback and request interruption. Applications can migrate their databases at
startup. The command preserves application data directories and does not
intentionally delete media or restore data. An application image rollback alone
does not undo a database migration. Use the approved Service backup and Restore
procedure if the application's migration cannot be reversed.

This entrypoint does not run baseline, Docker installation, kernel, GRUB,
reboot, retention, backup, node exporter, or cAdvisor tasks. It does not change
retention activation. An already active retention timer and existing backup
timers continue independently. It does not establish backup success or Restore
validity.

Use `media.yml` for full Guest configuration, including baseline, Docker,
kernel and possible reboot, retention, and monitoring configuration. A Rebuild
also needs the Terraform and Proxmox steps below. Neither entrypoint replaces
the dedicated backup configuration procedure.

New names or routes need separate AdGuard DNS and proxy configuration.
`media-applications.yml` changes neither `adguard-01` at `192.168.1.252` nor
`proxy-01` at `192.168.1.3`. Follow their runbooks and obtain separate command
approvals. Proxy TLS or certificate issuance is outside the application update
scope. Use the focused Nginx workflow in `docs/runbooks/proxy-01.md` when its
prerequisites hold.

The automated health checks do not prove DNS, proxy access controls,
authentication, GPU transcoding, backup success, or Restore validity. Obtain
approval for each required live validation command below. Record unperformed
checks as outstanding operator verification, not completed acceptance criteria.

## Full Guest apply order

1. Prepare and verify the Proxmox `media` storage through
   `docs/runbooks/proxmox-media-storage.md`.
2. Configure, reboot, and verify the Proxmox host through
   `docs/runbooks/proxmox-gpu-passthrough.md`.
3. Set `media_disk.size_gb` to an approved value. Confirm the VM ID, address,
   template ID, and SSH public key.
4. Apply Terraform through the platform procedure.
5. Inspect the attached `scsi1` disk. Confirm its identity and that it contains
   no data. Create a filesystem only on the confirmed disk, add its filesystem
   UUID to `/etc/fstab`, and mount it at `/srv/media`.
6. Create three independent 32-character hexadecimal API keys on a trusted
   operator machine. Write them to `/etc/media/secrets.env` on the guest:

   ```text
   JELLYFIN_API_KEY=<Jellyfin API key>
   SONARR_API_KEY=<random Sonarr API key>
   RADARR_API_KEY=<different random Radarr API key>
   ```

   The exact variable names are required. Set ownership to `root:root` and
   mode to `0600`. Do not reuse or commit the keys. The playbook stops before
   Compose startup when Compose cannot read the Sonarr or Radarr keys. The
   daily retention service also needs the Jellyfin key and the three APIs
   available on the guest when it runs.
7. Apply the Media Service:

   ```bash
   ansible-playbook playbooks/media.yml --limit media-01
   ```

8. Apply the AdGuard rewrites with the untracked AdGuard credentials:

   ```bash
   sh ./run-playbook.sh playbooks/adguard.yml --limit adguard-01
   ```

9. Confirm the local TLS certificate and key exist on `proxy-01`, then apply
   the proxy:

   ```bash
   sh ./run-playbook.sh playbooks/proxy.yml --limit proxy-01
   ```

The Media Service playbook starts Jellyfin, Seerr, Sonarr, Radarr, Prowlarr,
Bazarr, qBittorrent, and Byparr. It requires `/dev/dri/renderD128`, grants the Guest's
`render` group access, and passes the device and group ID to Jellyfin.
The playbook also starts cAdvisor as a separate Compose project at
`/opt/compose/cadvisor`.

The media-library Compose project removes orphaned services during deployment.
This removes services omitted from its current definition but preserves their
bind-mounted configuration and downloads. Review any manually added services in
that project before applying. AdGuard reconciles only listed rewrites, so remove
obsolete DNS rewrites through its interface after an approved service removal.
Keep retired application data until its deletion is separately approved.

## Storage and import policy

The Guest uses one media filesystem:

```text
/srv/media/
├── movies/
├── tv/
└── downloads/
    ├── complete/
    │   ├── movies/
    │   └── tv/
    └── incomplete/
```

Sonarr and Radarr receive `/srv/media` as `/data`. Configure qBittorrent
with `/data/downloads/complete/movies` and
`/data/downloads/complete/tv` as completed paths. Use
`/data/downloads/incomplete` for staging. The common `/data` mount and tracked
Servarr setting permit hard-link imports.

Jellyfin receives only `/srv/media/movies` as `/media/movies` and
`/srv/media/tv` as `/media/tv`. It does not receive downloads, so incomplete
files cannot appear in its libraries.

## Library-management policy

The playbook creates `/data/tv` in Sonarr and `/data/movies` in Radarr. It
creates an idempotent `1080p HEVC` profile in each service. The profile:

- permits only 1080p qualities and excludes 2160p and other 4K qualities
- allows upgrades through the highest available 1080p quality
- requires an HEVC, H.265, or x265 release title
- caps a Radarr film release at 8 GiB
- caps a Sonarr episode release at 3 GiB, the one-hour episode limit
- enables hard-link imports

Tracked configuration creates no indexers, download clients, sources,
providers, trackers, accounts, or download credentials.

After an approved apply, add films in Radarr with `/data/movies` and the
`1080p HEVC` profile. Add series in Sonarr with `/data/tv` and the same profile.
Select wanted seasons and enable future-episode monitoring. Title selection is
Operator-managed data.

## Application bootstrap

Application bootstrap needs runtime credentials and remains an operator step.
Use a password manager to generate and retain the passwords. Do not put these
credentials in inventory, Compose, command-line arguments, or this repository.

In Bazarr, select English and Portuguese (Portugal) as subtitle languages and
create the matching language profile. Enable the Embedded Subtitles and SubF2M
providers. Both need no account. SubF2M requires a browser user agent, and the
series minimum score stays at 80 so its results are accepted. Add SubDL and
OpenSubtitles.com after creating free accounts and enter their API keys in the
Bazarr interface. LegendasDivx is the European Portuguese source, but it needs a
forum account and may face Cloudflare challenges. Never put provider keys in
inventory, Compose, command-line arguments, or this repository.
Prowlarr and qBittorrent start without accounts, indexers, trackers,
providers, sources, or credentials. Add settings only after authorization, in
each application's interface.
Enable application authentication for Sonarr, Radarr, Prowlarr, Bazarr,
and qBittorrent. Set unique passwords in each application.

1. Open `https://jellyfin.idios` and complete the Jellyfin setup wizard. Create
   the normal Jellyfin administrator and configure libraries at `/media/movies`
   and `/media/tv`.
   In the playback transcoding settings, select Intel Quick Sync and set the
   device to `/dev/dri/renderD128`.
2. Create a dedicated Jellyfin administrator account for Seerr. Use a unique
   password. Do not use a person's Jellyfin account for this integration.
3. Open `https://requests.idios` and choose Jellyfin during Seerr setup.
4. Set the internal Jellyfin URL to `http://192.168.1.6:8096`.
5. Authenticate with the dedicated Jellyfin administrator account.
6. Set the external playback URL to `https://jellyfin.idios`.
7. Set the Seerr application URL to `https://requests.idios`.
8. In Seerr's Jellyfin settings, select **Import Jellyfin users**. Review the
   imported users and their request permissions.
9. Sign out and confirm that an imported non-administrator can sign in.
10. Add one Radarr server at `http://192.168.1.6:7878`. Use the API key from
    Radarr, `/data/movies` as the root folder, and the `1080p HEVC` profile.
    Mark it as the default non-4K server.
11. Add one Sonarr server at `http://192.168.1.6:8989`. Use the API key from
    Sonarr, `/data/tv` as the root folder, and the `1080p HEVC` profile. Mark it
    as the default non-4K server.
12. Leave 4K servers and override rules unconfigured.
13. Create one password-protected local Jellyfin account for every household
    viewer. Do not share accounts or allow anonymous access. Media retention
    treats every Jellyfin account as a viewer: a shared account hides one
    person's incomplete viewing, and an anonymous session stores no watch state.

Prowlarr reaches Byparr through the FlareSolverr proxy type. In Prowlarr, open
**Settings**, then **Indexers**, then **Add Proxy**. Choose **FlareSolverr** and
set the host to `http://byparr:8191`. Test and save, then assign the proxy to the
indexers that need challenge solving. Byparr has no authentication, so keep it
on its private network and review upstream release notes before changing the
pinned image.

Jellyfin Web receives a tracked `Request media` menu link that opens
`https://requests.idios`. Clear the browser cache after the first deployment if
the link does not appear.

## Local certificate trust

### Android TV HTTP exception

The TCL TV cannot install the local root certificate through its Settings app.
It uses `http://192.168.1.6:8096` instead. Other clients continue to use
`https://jellyfin.idios`; the HTTPS route and its certificate remain unchanged.

`media_guest_jellyfin_http_clients` in
`ansible/inventories/homelab/host_vars/media-01.yml` lists the approved individual
IPv4 addresses. The role default is an empty list. The tracked exception permits
only `192.168.1.96/32`, only TCP port `8096`, and only destination `192.168.1.6`.
It grants no access to Seerr or the administration ports.

Reserve `192.168.1.96` for the TV in the router's DHCP settings before deployment.
An address-based rule does not authenticate a device. Another device with that
address receives the same access. HTTP does not encrypt credentials, tokens, or
playback traffic. Keep this exception on the trusted LAN. Do not forward port
8096 through the router or disable HTTPS for other clients.

From `ansible/`, run these offline checks with the prepared controller:

```bash
ansible-playbook playbooks/media-firewall.yml --syntax-check
ansible-playbook playbooks/media-firewall.yml --limit media-01 --list-tasks
python -m unittest discover -s tests -p test_media_guest.py -v
```

After separate approval for the live change, apply only the firewall:

```bash
ansible-playbook playbooks/media-firewall.yml --limit media-01
```

This playbook validates firewall inputs, renders the firewall script and unit, and
enables the unit. A changed template restarts the firewall
unit through its handler. It does not update Docker containers, install packages,
or reboot the Guest. Existing established connections remain allowed.

On the TV, enter `http://192.168.1.6:8096` as a manual Jellyfin server address.
Confirm login and playback. From a client with local certificate trust, confirm
`https://jellyfin.idios` still works. With separate approval, inspect the live
`MEDIA-PROXY` rules and confirm a non-allowlisted LAN client cannot reach
`192.168.1.6:8096`. Confirm the TV still cannot reach the other published service
ports. Offline checks do not prove these live access controls.

To remove the exception, remove the TV address from
`media_guest_jellyfin_http_clients` and apply the same firewall-only command after
approval. Established connections can persist after removal. Close the TV app's
connection before checking that new HTTP connections fail. Do not flush unrelated
connection tracking entries.

### Clients with local CA support

The `.idios` certificate uses the local certificate authority. Install only the
public root certificate on each LAN and Tailscale client that needs these
routes. Never copy the certificate authority private key to a client. Mark the
public root certificate as trusted for website identification, then restart the
browser. The exact import procedure depends on the operating system.

Verify the certificate without bypassing validation:

```bash
curl -I https://jellyfin.idios
curl -I https://requests.idios
```

Do not use `curl -k` as an acceptance check. A successful request with `-k`
does not prove local certificate trust.

## Tailscale split DNS

In the Tailscale admin console:

1. Approve the `192.168.1.0/24` subnet route advertised by `tailscale-01`.
2. Add `192.168.1.252` as a restricted nameserver for the `idios` domain.
3. Enable Tailscale DNS settings for the intended clients.

On a remote Tailscale client, disconnect from the home LAN and verify:

```bash
nslookup jellyfin.idios
nslookup requests.idios
nslookup sonarr.idios
nslookup qbittorrent.idios
curl -I https://jellyfin.idios
curl -I https://requests.idios
curl -I https://qbittorrent.idios
```

All listed names must resolve to `192.168.1.3`. If resolution works but HTTPS trust
fails, install the same public local certificate authority used by LAN clients.

## Automatic cross-seeding

The library Compose project runs cross-seed 6.13.9 when
`media_library_cross_seed_enabled` is true. It uses only explicitly approved
private Prowlarr indexers as destinations. Public downloads can supply matching
files, but public indexers are not search destinations. Confirm each private
tracker's automation rules before selecting it.

cross-seed checks RSS every 30 minutes and searches up to 100 queries per indexer
daily, with a 60-second delay between searches. The qBittorrent completion hook
also submits each completed torrent for a search. These searches do not create
new tracker listings. A matching torrent must already exist on the destination.

The policy requires matching filenames and sizes. It disables partial matches,
rechecks every injected torrent, and resumes only when no bytes are missing.
It creates hardlinks below `/srv/media/downloads/cross-seeds` and uses the
`cross-seed-link` category, separate from Sonarr and Radarr's download categories.
Both Docker containers see the same `/data/downloads` path. cross-seed publishes
no Guest port and has no DNS or reverse-proxy route.

Hardlinks initially reuse the existing disk blocks. They retain those blocks
after the original download or library file is deleted. Media retention does not
remove cross-seeded torrents or these links. Check free disk space and each
tracker's ratio and minimum seed time before removing a cross-seeded torrent
and its linked data through qBittorrent. Do not delete the whole link directory.
cross-seed does not enforce tracker obligations or clean orphaned links.

### Provision and deploy

Obtain approval for these live steps. Keep tracker choices and credentials
outside tracked configuration.

1. Supply `/etc/media/cross-seed-auth.json` on the Guest as a root-owned regular
   file with mode `0600`. Its JSON object has `username` and `password` strings
   for the existing qBittorrent account. Do not reset the password, enable an
   authentication bypass, or store this file in Git. Stable cross-seed uses
   username/password login even when the Arr applications use a qBittorrent API
   key. Supply `/etc/media/secrets.env` and configure Prowlarr first.
2. Enable `media_library_cross_seed_enabled` in the Guest variables. Prepare
   application files without updating running Docker containers:

   ```bash
   cd ansible
   ansible-playbook playbooks/media-applications.yml --limit media-01 \
     -e '{"media_library_deploy": false, "media_guest_deploy": false}'
   ```

3. On the Guest, run the installed setup command with one `--indexer-id` argument
   for each approved private indexer. Get the IDs from Prowlarr's indexer API.
   Substitute real IDs for the placeholders:

   ```bash
   sudo /usr/local/libexec/homelab-cross-seed-setup \
     --indexer-id <first-private-id> --indexer-id <second-private-id>
   ```

   The command verifies the login and rejects public, disabled, or unsearchable
   indexers. It writes `/etc/media/cross-seed-runtime.json` as root with the
   application group and mode `0640`. Only cross-seed mounts it, read-only.
   It also writes `/srv/media-config/qbittorrent/cross-seed-webhook.curl` as the
   application user with mode `0600`. Neither command output nor the completion
   command contains the secret values. An unrelated completion hook blocks
   setup rather than being overwritten.
4. From the controller's `ansible/` directory, deploy the application changes:

   ```bash
   ansible-playbook playbooks/media-applications.yml --limit media-01
   ```

   The library role starts cross-seed, then configures and verifies the
   qBittorrent completion hook. It leaves authentication and seeding limits
   unchanged. The callback reads its API key from the protected curl file.
5. Update the Media Service's installed backup exporter with the current
   `backup_source_export_media_sources` before the next central backup. Follow
   the existing backup-source deployment procedure. The new source is
   `/srv/media-config/cross-seed`; the library Compose project already stops
   cross-seed before the exporter copies its database.
6. On the Guest, verify health without printing secrets:

   ```bash
   sudo docker compose -f /opt/compose/media-library/compose.yml \
     -p media-library ps cross-seed
   sudo docker compose -f /opt/compose/media-library/compose.yml \
     -p media-library exec -T cross-seed node -e \
     "fetch('http://127.0.0.1:2468/api/ping').then(r=>process.exit(r.ok?0:1))"
   ```

   Confirm that cross-seed reports both selected indexers and an authenticated
   qBittorrent connection. Treat logs as sensitive. Do not paste raw logs or
   authenticated URLs into Git or chat. A healthy daemon does not prove that a
   matching torrent exists or that another peer has downloaded from it.

After changing credentials or indexer selection, rerun setup with the approved
IDs, recreate cross-seed to pick up the replaced secret bind mount, then rerun
the setup command with `--configure-hook`. Preserve cross-seed's database and
torrent cache. Deleting them causes repeated tracker requests.

If Prowlarr temporarily disables an indexer after failures, cross-seed cannot
use it even when its configuration is valid. Respect the backoff. Check Prowlarr
health and the tracker's rules before testing again. Do not clear cross-seed's
database or force repeated searches to bypass a tracker limit.

To disable cross-seed, first disable its completion hook in qBittorrent's
download settings. Then set `media_library_cross_seed_enabled` to false and
apply the application playbook. Keep its configuration and linked torrents
until tracker obligations permit removing them.

During a Rebuild, restore `/srv/media-config/cross-seed` with the other application
configuration. Supply the root-only login separately and regenerate the runtime
integration file before starting the library project. Run the setup command
again to refresh the backed-up curl configuration and completion hook.

## Automated backup

The central daily timer collects `media-01` into the encrypted Restic
repository prefix `homelab/media-01`. It retains 7 daily, 4 weekly, 12 monthly,
and 2 yearly snapshots. The restricted source account accepts one pinned key
from `backup-01` and can only run the root-owned fixed exporter. It cannot
select a path or remote command.

The fixed exporter stops both Media Service Compose projects before it reads
Operator-managed data. It restarts both projects and requires the Jellyfin and
Seerr health checks to pass before it publishes the Service backup. The source
list includes:

- `/opt/compose/media/compose.yml`
- `/opt/compose/media-library/compose.yml`
- `/etc/media/jellyfin-web-config.json`
- `/var/lib/media/jellyfin/config`, including Jellyfin configuration and
  databases
- `/var/lib/media/seerr/config`, including Seerr configuration, databases, and
  request history
- `/srv/media-config/sonarr`, `/srv/media-config/radarr`,
  `/srv/media-config/prowlarr`, `/srv/media-config/bazarr`,
  `/srv/media-config/qbittorrent`, and `/srv/media-config/cross-seed`, including
  application configuration and databases

The exporter stops the library-services project before collecting those six
configuration directories. Use `sqlite` mode for one live SQLite
database or `sqlite_directory` for a directory that contains only SQLite
databases. Both modes use SQLite's online backup command. File and directory
modes are available for configuration and non-database request-history
formats. The request-history source includes Seerr's database. Record monitored
series and films as Operator-managed data before a Rebuild. Byparr is stateless
and adds no backup source.

The exporter rejects `/etc/media/secrets.env`, `/etc/media/cross-seed-auth.json`,
`/etc/media/cross-seed-runtime.json`, `/srv/media`,
`/var/lib/media/jellyfin/cache`, and any path below them as a source. The
Service backup therefore contains no separately supplied runtime API secrets,
replaceable media files, or Jellyfin cache files. Application login and
integration credentials stored inside application configuration are included
in the encrypted Service backup. Supply `/etc/media/secrets.env` separately
after a Rebuild. Regenerate cross-seed's external integration secrets separately.

The directory exporter prunes these replaceable runtime log directories before
symlink inspection, traversal, and copying:

- `/var/lib/media/seerr/config/logs`
- `/srv/media-config/cross-seed/logs`

Seerr and cross-seed recreate these logs and their rotation symlinks. The exporter
neither follows nor copies excluded symlinks. It still rejects any nonexcluded
symlink with exit 66, including links in prefix siblings such as `logs-old`.
Seerr request history, settings, and databases remain covered. Cross-seed
configuration, databases, and admission integration data remain covered.
After approval, update the installed exporter through the existing backup-source
deployment procedure before retrying central collection. This change does not
require an application image update.

### Offline application data coverage

From `ansible/`, run the existing repository test entrypoint with Python that
has Ansible, Jinja2, and PyYAML installed:

```bash
python -m unittest discover -s tests -v
```

CI runs the same entrypoint. `test_media_backup_coverage.py` renders both
tracked Media Service Compose templates with role defaults and tracked Guest
variables. It parses their mounts without Docker or runtime secret expansion.
It requires no credentials, B2 access, live backup, or managed infrastructure.

Every declared persistent mount needs a source in
`backup_source_export_media_sources` or an explicit exclusion in
`backup_source_export_media_exclusion_reasons` with a nonempty reason.
Keep the path reasons synchronized with
`backup_source_export_media_excluded_paths` and per-source `exclude_paths`.
Directory sources cover their descendants. A file source cannot cover a
directory's descendants. Shared mounts use the same coverage definition.
Read-only application data still needs coverage. The `/srv/media` exclusion
covers replaceable media and downloads even when an application mounts them
read-only. Applications with no persistent mounts and tmpfs mounts need no
Service backup source.

Named volumes require an exclusion keyed as `volume:<effective-volume-name>`.
For example, `volume:media-library_scratch` identifies a project-scoped
`scratch` volume. An explicit Compose volume `name` takes precedence.
A host directory backup does not prove coverage of a Docker-managed volume.
Before keeping Operator-managed data in a named volume, add a supported
export method and extend the comparison. Do not exclude required data merely
to pass CI. Anonymous volumes and relative bind paths fail the comparison.
Use named sources or absolute Guest paths. This check covers declared mounts,
not persistence declared only inside an image.

Configuration coverage does not prove exporter deployment, backup success,
Restic integrity, or Restore validity. Issue #26 still requires live exporter
and runbook verification under separate operator approval.

## Retention review and activation

The daily `homelab-media-retention.timer` starts in report mode. The service
runs after Docker and requires reachable Jellyfin, Sonarr, and Radarr APIs plus
all three keys in `/etc/media/secrets.env`. Its first run
creates durable state at `/var/lib/media-retention/state.json`. It keeps
report-only mode for at least seven days from that run. Review
`/var/lib/media-retention/report.json` each day and confirm each candidate path
against Jellyfin and the Sonarr or Radarr record. The report and state are not
included in the Service backup.

Before approval, confirm the `JELLYFIN_API_KEY` entry in
`/etc/media/secrets.env` is a Jellyfin API key and that both Servarr keys are
present. Then explicitly activate retention on `media-01`:

```bash
sudo /usr/local/sbin/homelab-media-retention --activate
```

Activation is stored in the durable state file. Do not edit that file by hand.
The next daily run can delete candidates only after the seven-day report
period. Each candidate must be marked watched by every Jellyfin account, with
no account inactivity cutoff, and remain watched for five days. The policy
keeps requested seasons and a complete season before and after the requested
season range when those seasons exist. It sends file removals through the
Radarr movie-file and Sonarr episode-file APIs. It does not call `rm` or unlink
media directly.

The atomic textfile metric
`/var/lib/node_exporter/textfile_collector/media_retention.prom` reports mode,
failures, deletions, and the last success and failure timestamps. Check
`homelab_media_retention_failure_state` in Grafana after each run.

## Incorrect deletion recovery

Media files are excluded from Service backups and cannot be recovered from
Backblaze snapshots. Stop the retention timer immediately:

```bash
sudo systemctl disable --now homelab-media-retention.timer
```

Record the deleted path and Arr record ID from the retention report or
application logs. Restore the media from an independent media backup if one
exists. Otherwise reacquire it through the approved Sonarr or Radarr library
workflow. Re-add the title and verify its path and playback in Jellyfin.
Review the requested-season buffer and report candidates before re-enabling the
timer. Do not attempt to restore media from the central Service backup.

`backup-01` publishes last-success and last-failure timestamps with
`target="media-01"` through node exporter's textfile collector. Prometheus
records backup age and failure state and applies the standard missing, failed,
and stale backup alerts.

## Restore prerequisites

Before a Restore:

1. Rebuild `media-01` with Terraform and Ansible.
2. Provide `/etc/media/secrets.env` through the approved external secret
   process. Do not copy it from a snapshot. Supply the root-only qBittorrent
   login and regenerate the runtime cross-seed integration file through the
   cross-seed setup command after restoring the application configuration.
3. Identify the intended Restic snapshot and confirm that the replacement
   Guest has enough system-disk space for the restored configuration and data.
4. Stop both Media Service Compose projects:

   ```bash
   sudo docker compose -f /opt/compose/media/compose.yml -p media stop
   sudo docker compose -f /opt/compose/media-library/compose.yml -p media-library stop
   ```

Complete the external credential handoff in Part 1, Step 3 of
`docs/runbooks/manual-recovery.md`. Restore into a protected temporary
directory on `backup-01`:

```bash
sudo install -d -m 0700 /root/restore/media-01/snapshot
sudo restic -r 'b2:<bucket>:homelab/media-01' restore <snapshot> \
  --target /root/restore/media-01/snapshot
manifest=$(sudo find /root/restore/media-01/snapshot -type f -name manifest -print -quit)
test -n "$manifest"
payload=$(dirname "$manifest")
sudo sh -c 'cd "$1" && sha256sum -c --strict checksums.sha256' sh "$payload"
```

Stop if the manifest is missing or a checksum fails. Inspect `files` below
`"$payload"` and confirm that it lists only the intended configuration,
database, and request-history paths. Confirm that neither `/srv/media` content
nor `/etc/media/secrets.env` appears.

Copy the validated payload to `media-01` through an authenticated administrator
channel. Keep the current destination paths as a timestamped rollback copy.
Install each restored file with the ownership and mode required by its service
role.

For every restored SQLite database, run:

```bash
sqlite3 <restored-database> 'PRAGMA integrity_check;'
sqlite3 <restored-database> 'PRAGMA foreign_key_check;'
```

`PRAGMA integrity_check` must return only `ok`.
`PRAGMA foreign_key_check` must return no rows.

Before starting the library project, complete cross-seed's external credential
provisioning above. Then start the Media Service:

```bash
sudo docker compose -f /opt/compose/media/compose.yml -p media up -d
sudo docker compose -f /opt/compose/media-library/compose.yml -p media-library up -d
curl -fsS http://192.168.1.6:8096/health
curl -fsS http://192.168.1.6:5055/api/v1/settings/public >/dev/null
```

Confirm that Jellyfin reads its restored configuration and opens its databases.
Confirm that Seerr shows the expected request history. Confirm that Prometheus
still scrapes `192.168.1.6:9100`. Media files are outside the Restore and must
remain on, or be reacquired onto, the media disk.

Node exporter listens on port `9100`, and cAdvisor listens on
`192.168.1.6:8080` for Prometheus on `monitoring-01`. Do not expose either
metric endpoint outside the homelab LAN. cAdvisor starts as a separate Compose
project at `/opt/compose/cadvisor`; it does not start the Media Service.

## Offline validation

From `terraform/`:

```bash
terraform fmt -check -recursive
cd environments/homelab
terraform validate
```

From `ansible/`:

```bash
ansible-inventory --graph
ansible-playbook playbooks/media.yml --syntax-check
ansible-playbook playbooks/media-applications.yml --syntax-check
ansible-playbook playbooks/media-applications.yml --list-tasks --limit media-01
sh ./run-playbook.sh playbooks/proxy.yml --syntax-check
ansible-playbook playbooks/adguard.yml --syntax-check
ansible-playbook playbooks/site.yml --syntax-check
python -m unittest discover -s tests
```

These checks do not contact managed infrastructure. They do not prove
application bootstrap, certificate trust, DNS behavior, GPU passthrough, or
service health.

## Live validation

For Prowlarr and Bazarr configuration summaries, use the allowlisted commands
in [credential-safe Service diagnostics](service-diagnostics.md). Never print
full application configuration or raw authenticated API responses into a
session or issue. Each diagnostic command requires approval before execution.

After an approved apply, obtain approval for each diagnostic command before
execution. Verify on `media-01`:

```bash
sudo docker compose -f /opt/compose/media/compose.yml ps
sudo docker compose -f /opt/compose/media-library/compose.yml ps
sudo docker compose -f /opt/compose/media/compose.yml exec jellyfin \
  test -r /dev/dri/renderD128
sudo docker compose -f /opt/compose/cadvisor/compose.yml ps
curl -fsS http://192.168.1.6:8096/health
curl -fsS http://192.168.1.6:5055/api/v1/settings/public >/dev/null
```

From a LAN client with local certificate trust:

```bash
nslookup jellyfin.idios 192.168.1.252
nslookup requests.idios 192.168.1.252
curl -I https://jellyfin.idios
curl -I https://requests.idios
```

Confirm these application behaviors:

- Jellyfin playback works through `https://jellyfin.idios`.
- Each administration route accepts only LAN and Tailscale source addresses and
  prompts for the application's own login.
- Direct connections to ports 6767, 7878, 8086, 8989, and 9696 from LAN
  clients fail. Nginx at `192.168.1.3` can reach those ports.
- Sonarr and Radarr report healthy APIs on `192.168.1.6:8989` and
  `192.168.1.6:7878`.
- The `1080p HEVC` profile permits only 1080p, has the highest 1080p quality as
  its cutoff, and enforces the 8 GiB film and 3 GiB episode caps.
- A disposable import shares device and inode numbers with its completed
  download source. Confirm with `stat -c '%d:%i %n'`.
- The incomplete downloads directory is absent from Jellyfin's mounts and
  libraries.
- A forced 1080p transcode reports hardware acceleration in the Jellyfin
  dashboard and logs.
- Jellyfin Web displays the `Request media` menu link.
- The link opens `https://requests.idios`.
- An imported Jellyfin user can sign in to Seerr.
- Seerr's playback action opens `https://jellyfin.idios`.
- Prometheus reports `192.168.1.6:9100` as up.
- Prometheus reports `192.168.1.6:8080` as up.

Also confirm that neither hostname has public DNS and no router forwards ports
443, 8096, or 5055 to the Media Service.
