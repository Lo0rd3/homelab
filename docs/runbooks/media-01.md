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

The playbook installs the Debian baseline, Docker, node exporter, and cAdvisor.
It creates root-owned paths at `/opt/compose/media`, `/srv/media`, `/etc/media`,
and `/var/lib/node_exporter/textfile_collector`. It also creates an empty
`/etc/media/secrets.env` file owned by `root:root` with mode `0600`.

The playbook does not start acquisition services and does not supply provider
credentials. Add runtime secrets to `/etc/media/secrets.env` through an
approved external process. Do not commit the file or its values.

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
ansible-playbook playbooks/site.yml --syntax-check
python -m unittest discover -s tests
```

These commands do not prove that the Guest is reachable or that the media disk
has enough physical backing.

## Live verification

After an approved apply, verify that Docker, node exporter, and cAdvisor are
running. Also verify that Prometheus reports `192.168.1.6:9100` and
`192.168.1.6:8080` as up. Inspect the attached media disk before any filesystem
or mount operation. This foundation does not partition, format, or mount the
Guest disk.
