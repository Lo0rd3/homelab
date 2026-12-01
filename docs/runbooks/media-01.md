# Media Service

`media-01` is a Debian 12 Docker VM at `192.168.1.6`. Terraform assigns VM ID
102, four virtual CPU cores, 8 GiB of RAM, a 32 GiB system disk, and a separate
media disk on the Proxmox `media` datastore.

The tracked Terraform example requests a 100 GiB media disk. This example allocation
is not a statement of the physical datastore capacity. Set
`media_disk.size_gb` to an approved value that fits the datastore before
applying Terraform.

## Apply order

1. Prepare and verify the Proxmox `media` storage with
   `docs/runbooks/proxmox-media-storage.md`.
2. Review the copied Terraform variables. Confirm the media disk allocation,
   VM ID, address, template ID, and SSH public key.
3. Apply Terraform through the platform procedure.
4. Inspect the attached `scsi1` disk inside the Guest. Confirm its identity and
   that it contains no data. Create a filesystem only on the confirmed media
   disk, add its filesystem UUID to `/etc/fstab`, and mount it at `/srv/media`.
   The playbook refuses to create the layout when `/srv/media` is not a
   dedicated mount.
5. Create two independent random API keys on a trusted operator machine. Write
   them to the protected runtime file on the Guest:

   ```text
   SONARR_API_KEY=<random Sonarr API key>
   RADARR_API_KEY=<different random Radarr API key>
   ```

   Set `/etc/media/secrets.env` ownership to `root:root` and mode to `0600`.
   Do not reuse these keys or commit their values. The playbook stops before
   container startup when this file is missing or has broader permissions.
6. Run the dedicated playbook from `ansible/`:

   ```bash
   ansible-playbook playbooks/media.yml --limit media-01
   ```

The playbook installs the Debian baseline, Docker, Sonarr, Radarr, and node
exporter. Sonarr and Radarr publish their APIs only on the Guest loopback
address. The playbook uses their protected API keys to create `/data/tv` and
`/data/movies` root folders and an idempotent `1080p HEVC` profile in each
service.

The profile permits 1080p qualities, excludes 2160p and other 4K qualities,
requires an HEVC, H.265, or x265 release title, caps films at 8 GiB, and caps an
episode release at 3 GiB. Sonarr uses the episode cap for a one-hour episode.
The tracked configuration creates no indexers, download clients, sources,
providers, trackers, accounts, or download credentials.

## Storage layout

The Guest uses one filesystem tree:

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

Sonarr and Radarr receive `/srv/media` as `/data`. Configure any future
download client with `/data/downloads/complete/movies` and
`/data/downloads/complete/tv` as completed paths. Use
`/data/downloads/incomplete` for staging. The common `/data` mount lets imports
use hard links instead of copying file data.

Jellyfin libraries must use only `/srv/media/movies` and `/srv/media/tv`.
Do not mount or scan `/srv/media/downloads`, so incomplete files cannot appear
in a Jellyfin library.

After an approved apply, add films in Radarr with the `/data/movies` root and
the `1080p HEVC` profile. Add series in Sonarr with `/data/tv` and the same
profile. Select the wanted seasons and enable future-episode monitoring. Title
selection is Operator-managed data and is not stored in this repository.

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
ansible-playbook playbooks/site.yml --syntax-check
python -m unittest discover -s tests
```

These commands validate the tracked Compose and bootstrap contracts. They do
not prove that the Guest is reachable, that the API keys work, or that the
media disk has enough physical backing.

## Live verification

After an approved apply:

1. Verify that Sonarr, Radarr, Docker, and node exporter are running. Verify
   that Prometheus reports `192.168.1.6:9100` as up.
2. In each service, confirm that the `1080p HEVC` profile has only 1080p
   qualities and requires a custom-format score of 100. Confirm the 8 GiB film
   cap in Radarr and the 3 GiB episode cap in Sonarr.
3. Before configuring a download client, verify that the import source and
   library destination report the same filesystem device:

   ```bash
   stat -c '%d %n' \
     /srv/media/downloads/complete/movies /srv/media/movies \
     /srv/media/downloads/complete/tv /srv/media/tv
   ```

4. Import one disposable test file through each service. Compare the source and
   destination inode numbers with `stat -c '%d:%i %n'`. Equal device and inode
   values confirm a hard-link import. Remove both names after the check.
5. Confirm that completed imports leave no second allocation with `du`, then
   apply the download client's approved seeding or cleanup policy. A hard link
   retains two names but only one file-data allocation.
6. Put a disposable file under `/data/downloads/incomplete`. Confirm that it is
   absent from Jellyfin scans and libraries, then remove it.

The playbook does not partition, format, or mount the Guest disk. This operator
step remains manual because choosing or formatting the wrong block device would
destroy data.
