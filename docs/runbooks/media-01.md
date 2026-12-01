# Media Service Guest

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
4. Run the dedicated playbook from `ansible/`:

   ```bash
   ansible-playbook playbooks/media.yml --limit media-01
   ```

The playbook installs the Debian baseline, Docker, and node exporter. It creates
root-owned paths at `/opt/compose/media`, `/srv/media`, `/etc/media`,
`/var/lib/media/databases`, and `/var/lib/media/request-history`. It also
creates an empty `/etc/media/secrets.env` file owned by `root:root` with mode
`0600`.

The playbook does not start acquisition services and does not supply provider
credentials. Add runtime secrets to `/etc/media/secrets.env` through an
approved external process. Do not commit the file or its values.

## Automated backup

The central daily timer collects `media-01` into the encrypted Restic
repository prefix `homelab/media-01`. It retains 7 daily, 4 weekly, 12 monthly,
and 2 yearly snapshots. The restricted source account accepts one pinned key
from `backup-01` and can only run the root-owned fixed exporter. It cannot
select a path or remote command.

The tracked source list covers these categories:

- configuration under `/opt/compose/media` and `/etc/media`
- databases under `/var/lib/media/databases`
- request history under `/var/lib/media/request-history`

Later Media Service roles can add exact paths through
`backup_source_export_media_sources`. Use `sqlite` mode for one live SQLite
database or `sqlite_directory` for a directory that contains only SQLite
databases. Both modes use SQLite's online backup command. File and directory
modes are available for configuration and non-database request-history
formats.

The exporter excludes `/etc/media/secrets.env`. It also rejects `/srv/media`
and any path below it as a source. The service backup therefore contains no
runtime secrets or replaceable media files. Supply runtime secrets separately
after a Rebuild.

`backup-01` publishes last-success and last-failure timestamps with
`target="media-01"` through node exporter's textfile collector. Prometheus
records backup age and failure state and applies the standard missing, failed,
and stale backup alerts.

## Restore prerequisites

Before a Restore:

1. Rebuild `media-01` with Terraform and Ansible.
2. Provide `/etc/media/secrets.env` through the approved external secret
   process. Do not copy it from a snapshot.
3. Identify the intended Restic snapshot and confirm that the replacement
   Guest has enough system-disk space for the restored configuration and data.
4. Stop every Media Service that writes to a destination database or
   request-history path. The exact commands depend on the service roles that
   are installed.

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

Start the installed Media Services. Confirm that each service reports healthy,
reads its restored configuration, opens its database without an error, and
shows the expected request history. Confirm that Prometheus still scrapes
`192.168.1.6:9100`. Media files are outside the Restore and must remain on, or
be reacquired onto, the media disk.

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

These commands do not prove that the Guest is reachable or that the media disk
has enough physical backing.

## Live verification

After an approved apply, verify that Docker and node exporter are running. Also
verify that Prometheus reports `192.168.1.6:9100` as up. Inspect the attached
media disk before any filesystem or mount operation. This foundation does not
partition, format, or mount the Guest disk.
