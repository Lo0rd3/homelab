# Media Service

`media-01` is a Debian 12 Docker VM at `192.168.1.6`. It runs Jellyfin, Seerr,
Sonarr, and Radarr. Nginx provides two private HTTPS routes:

- `https://jellyfin.idios` for playback
- `https://requests.idios` for media requests

Terraform assigns VM ID 102, four virtual CPU cores, 8 GiB of RAM, a 32 GiB
system disk, and a separate media disk on the Proxmox `media` datastore. The
tracked Terraform example requests a 100 GiB media disk. This example allocation
does not state the physical datastore capacity.

## Private access model

Jellyfin and Seerr publish ports 8096 and 5055 only on `192.168.1.6`. Sonarr and
Radarr publish their APIs only on the Guest loopback address. AdGuard resolves
the `.idios` names to the private proxy address, `192.168.1.3`. The proxy has no
public address in Tracked configuration.

Do not create public DNS records, router port forwards, or public proxy routes
for these names. Tailscale clients use the advertised `192.168.1.0/24` subnet
route and split DNS.

## Operator-managed data and secrets

Ansible creates these paths:

- `/opt/compose/media` for the Jellyfin and Seerr Compose file
- `/opt/compose/media-library` for the Sonarr and Radarr Compose file
- `/var/lib/media/jellyfin` for Jellyfin configuration and cache
- `/var/lib/media/seerr` for Seerr configuration
- `/srv/media-config` for Sonarr and Radarr configuration
- `/srv/media` for the media filesystem
- `/etc/media/secrets.env` for the Sonarr and Radarr API keys
- `/var/lib/node_exporter/textfile_collector` for Media Service metrics

Ansible keeps `/etc/media/secrets.env` outside Git with `root:root` ownership
and mode `0600`. The API keys enter only the applicable Sonarr or Radarr
container. Jellyfin and Seerr do not receive them. Application data is
Operator-managed data.

## Apply order

1. Prepare and verify the Proxmox `media` storage through
   `docs/runbooks/proxmox-media-storage.md`.
2. Set `media_disk.size_gb` to an approved value. Confirm the VM ID, address,
   template ID, SSH public key, and physical capacity.
3. Apply Terraform through the platform procedure.
4. Inspect the attached `scsi1` disk inside the Guest. Confirm its identity and
   that it contains no data. Create a filesystem only on the confirmed media
   disk, add its filesystem UUID to `/etc/fstab`, and mount it at `/srv/media`.
   The playbook refuses to create the layout when `/srv/media` is not a
   dedicated mount.
5. Create two independent 32-character hexadecimal API keys on a trusted
   operator machine. Write them to the protected runtime file on the Guest:

   ```text
   SONARR_API_KEY=<random Sonarr API key>
   RADARR_API_KEY=<different random Radarr API key>
   ```

   Set `/etc/media/secrets.env` ownership to `root:root` and mode to `0600`.
   Do not reuse or commit the keys. The playbook stops before container startup
   when Compose cannot read both keys.
6. Apply the Media Service from `ansible/`:

   ```bash
   ansible-playbook playbooks/media.yml --limit media-01
   ```

7. Apply the AdGuard rewrites with the untracked AdGuard credentials:

   ```bash
   sh ./run-playbook.sh playbooks/adguard.yml --limit adguard-01
   ```

8. Confirm the local TLS certificate and key exist on `proxy-01`, then apply
   the proxy:

   ```bash
   sh ./run-playbook.sh playbooks/proxy.yml --limit proxy-01
   ```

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

Sonarr and Radarr receive `/srv/media` as `/data`. Configure a future download
client with `/data/downloads/complete/movies` and
`/data/downloads/complete/tv` as completed paths. Use
`/data/downloads/incomplete` for staging. The common `/data` mount and tracked
Servarr setting permit hard-link imports.

Jellyfin receives only `/srv/media/movies` as `/media/movies` and
`/srv/media/tv` as `/media/tv`. It does not receive the downloads directory, so
an incomplete download cannot appear in its libraries.

## Library-management policy

The playbook creates `/data/tv` in Sonarr and `/data/movies` in Radarr. It
creates an idempotent `1080p HEVC` profile in each service. The profile:

- permits only 1080p qualities and excludes 2160p and other 4K qualities
- allows upgrades through the highest available 1080p quality
- requires an HEVC, H.265, or x265 release title
- caps a Radarr film release at 8 GiB
- caps a Sonarr episode release at 3 GiB, which is the one-hour episode limit
- enables hard-link imports

Tracked configuration creates no indexers, download clients, sources,
providers, trackers, accounts, or download credentials.

After an approved apply, add films in Radarr with `/data/movies` and the
`1080p HEVC` profile. Add series in Sonarr with `/data/tv` and the same profile.
Select the wanted seasons and enable future-episode monitoring. Title selection
is Operator-managed data.

The Media Service playbook also starts cAdvisor as a separate Compose project
at `/opt/compose/cadvisor`. Node exporter listens on port `9100`, and cAdvisor
listens on `192.168.1.6:8080` for Prometheus on `monitoring-01`. Do not expose
either metric endpoint outside the homelab LAN.

## Application bootstrap

Application bootstrap needs runtime credentials and remains an operator step.
Use a password manager to generate and retain the passwords. Do not put these
credentials in inventory, Compose, command-line arguments, or this repository.

1. Open `https://jellyfin.idios` and complete the Jellyfin setup wizard. Create
   the normal Jellyfin administrator. Add libraries at `/media/movies` and
   `/media/tv`.
2. Create a dedicated Jellyfin administrator account for Seerr. Use a unique
   password. Do not use a person's Jellyfin account for this integration.
3. Open `https://requests.idios` and choose Jellyfin during Seerr setup.
4. Set the internal Jellyfin URL to `http://192.168.1.6:8096`.
5. Authenticate with the dedicated Jellyfin administrator account.
6. Set the external playback URL to `https://jellyfin.idios`.
7. Set the Seerr application URL to `https://requests.idios`.
8. In Seerr's Jellyfin settings, select `Import Jellyfin users`. Review the
   imported users and their request permissions.
9. Sign out and confirm that an imported non-administrator can sign in.

Jellyfin Web receives a tracked `Request media` menu link that opens
`https://requests.idios`. Clear the browser cache after the first deployment if
the link does not appear.

## Local certificate trust

The `.idios` certificate uses the local certificate authority. Install only the
public root certificate on each LAN and Tailscale client that needs these
routes. Never copy the certificate authority private key to a client. Mark the
public root certificate as trusted for website identification, then restart the
browser.

Verify the certificate without bypassing validation:

```bash
curl -I https://jellyfin.idios
curl -I https://requests.idios
```

Do not use `curl -k` as an acceptance check.

## Tailscale split DNS

In the Tailscale admin console:

1. Approve the `192.168.1.0/24` subnet route advertised by `tailscale-01`.
2. Add `192.168.1.252` as a restricted nameserver for the `idios` domain.
3. Enable Tailscale DNS settings for the intended clients.

On a remote Tailscale client, disconnect from the home LAN and verify that both
names resolve to `192.168.1.3`. Verify both HTTPS routes without bypassing
certificate validation.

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
sh ./run-playbook.sh playbooks/proxy.yml --syntax-check
ansible-playbook playbooks/adguard.yml --syntax-check
ansible-playbook playbooks/site.yml --syntax-check
python -m unittest discover -s tests
```

These checks do not contact managed infrastructure. They do not prove API key
validity, application bootstrap, certificate trust, DNS behavior, import
behavior, or service health.

## Live validation

After an approved apply:

1. Verify the four containers and their health endpoints on `media-01`:

   ```bash
   sudo docker compose -f /opt/compose/media/compose.yml ps
   sudo docker compose -f /opt/compose/media-library/compose.yml ps
   sudo docker compose -f /opt/compose/cadvisor/compose.yml ps
   curl -fsS http://192.168.1.6:8096/health
   curl -fsS http://192.168.1.6:5055/api/v1/settings/public >/dev/null
   ```

2. In Sonarr and Radarr, confirm that `1080p HEVC` permits only 1080p and
   requires a custom-format score of 100. Confirm the 8 GiB film cap and 3 GiB
   episode cap.
3. Verify that import sources and destinations report the same filesystem
   device:

   ```bash
   stat -c '%d %n' \
     /srv/media/downloads/complete/movies /srv/media/movies \
     /srv/media/downloads/complete/tv /srv/media/tv
   ```

4. Import one disposable test file through each service. Compare source and
   destination inode numbers with `stat -c '%d:%i %n'`. Equal device and inode
   values confirm a hard-link import. Remove both names after the check.
5. Confirm with `du` that each hard link has one file-data allocation. Apply
   the future download client's approved seeding or cleanup policy.
6. Put a disposable file under `/data/downloads/incomplete`. Confirm that it is
   absent from Jellyfin scans and libraries, then remove it.
7. From a LAN client with local certificate trust, verify the private DNS and
   HTTPS routes. Confirm Jellyfin playback, the `Request media` link, and Seerr
   sign-in for an imported Jellyfin user.
8. Confirm that Prometheus reports `192.168.1.6:9100` and
   `192.168.1.6:8080` as up. Confirm that neither hostname has public DNS and
   no router forwards ports 443, 8096, or 5055 to the Media Service.

The playbook does not partition, format, or mount the Guest disk. That operator
step remains manual because choosing or formatting the wrong block device would
destroy data.
