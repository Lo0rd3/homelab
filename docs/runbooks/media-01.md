# Media Service

`media-01` is a Debian 12 Docker VM at `192.168.1.6`. It runs Jellyfin and
Seerr. Nginx provides the private HTTPS routes:

- `https://jellyfin.idios` for playback
- `https://requests.idios` for media requests

Terraform assigns VM ID 102, four virtual CPU cores, 8 GiB of RAM, a 32 GiB
system disk, and a separate media disk on the Proxmox `media` datastore. The
tracked Terraform example requests a 100 GiB media disk. This example allocation
does not state the physical datastore capacity.

The Guest receives the approved Intel GPU through the
`media-intel-uhd-630` Proxmox PCI mapping. Follow
`docs/runbooks/proxmox-gpu-passthrough.md` before applying that attachment.

## Private access model

The containers publish ports 8096 and 5055 only on the Guest's private address,
`192.168.1.6`. AdGuard resolves both `.idios` names to the private proxy address,
`192.168.1.3`. The proxy has no public address in Tracked configuration.

Do not create public DNS records, router port forwards, or public proxy routes
for these names. Tailscale clients reach the same private proxy through the
advertised `192.168.1.0/24` subnet route and split DNS.

## Operator-managed data and secrets

Ansible creates these paths:

- `/opt/compose/media` for the generated Compose file
- `/var/lib/media/jellyfin` for Jellyfin configuration and cache
- `/var/lib/media/seerr` for Seerr configuration
- `/srv/media/library` for media mounted read-only in Jellyfin
- `/etc/media/secrets.env` for runtime secrets
- `/var/lib/node_exporter/textfile_collector` for Media Service metrics

Ansible keeps `/etc/media/secrets.env` outside Git with `root:root` ownership
and mode `0600`. Supply future container secrets through an approved external
secret process. Never commit the file or its values. Seerr runs as UID 1000, so
Ansible owns `/var/lib/media/seerr/config` as UID and GID 1000. Application data
is Operator-managed data, not a secret file.

The playbook does not partition, format, or mount the separate media disk. Check
the disk and establish the approved persistent mount at `/srv/media` before
adding media. Do not format a disk until its identity and backup status have
been confirmed.

## Apply order

1. Prepare and verify the Proxmox `media` storage through
   `docs/runbooks/proxmox-media-storage.md`.
2. Configure, reboot, and verify the Proxmox host through
   `docs/runbooks/proxmox-gpu-passthrough.md`.
3. Set `media_disk.size_gb` to an approved value. Confirm the VM ID, address,
   template ID, and SSH public key.
4. Apply Terraform through the platform procedure.
5. Inspect the attached media disk and establish the approved `/srv/media`
   mount if media will be added.
6. Apply the Media Service:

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

The Media Service playbook starts Jellyfin and Seerr. It does not start
acquisition services. It requires `/dev/dri/renderD128`, grants the Guest's
`render` group access, and passes the device and group ID to Jellyfin.
The playbook also starts cAdvisor as a separate Compose project at
`/opt/compose/cadvisor`.

## Application bootstrap

Application bootstrap needs runtime credentials and remains an operator step.
Use a password manager to generate and retain the passwords. Do not put these
credentials in inventory, Compose, command-line arguments, or this repository.

1. Open `https://jellyfin.idios` and complete the Jellyfin setup wizard. Create
   the normal Jellyfin administrator and configure libraries below `/media`.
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

Jellyfin Web receives a tracked `Request media` menu link that opens
`https://requests.idios`. Clear the browser cache after the first deployment if
the link does not appear.

## Local certificate trust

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
curl -I https://jellyfin.idios
curl -I https://requests.idios
```

Both names must resolve to `192.168.1.3`. If resolution works but HTTPS trust
fails, install the same public local certificate authority used by LAN clients.

Node exporter listens on port `9100`, and cAdvisor listens on
`192.168.1.6:8080` for Prometheus on `monitoring-01`. Do not expose either
metric endpoint outside the homelab LAN. cAdvisor starts as a separate Compose
project at `/opt/compose/cadvisor`; it does not start any media container.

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

These checks do not contact managed infrastructure. They do not prove
application bootstrap, certificate trust, DNS behavior, GPU passthrough, or
service health.

## Live validation

After an approved apply, verify on `media-01`:

```bash
sudo docker compose -f /opt/compose/media/compose.yml ps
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
