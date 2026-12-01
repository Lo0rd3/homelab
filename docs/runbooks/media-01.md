# Media Service Guest

`media-01` is a Debian 12 Docker VM at `192.168.1.6`. Terraform assigns VM ID
102, four virtual CPU cores, 8 GiB of RAM, a 32 GiB system disk, and a separate
media disk on the Proxmox `media` datastore.

The Guest receives the approved Intel GPU through the
`media-intel-uhd-630` Proxmox PCI mapping. Follow
`docs/runbooks/proxmox-gpu-passthrough.md` before applying that attachment.

The tracked Terraform example requests a 100 GiB media disk. This example allocation
is not a statement of the physical datastore capacity. Set
`media_disk.size_gb` to an approved value that fits the datastore before
applying Terraform.

## Apply order

1. Prepare and verify the Proxmox `media` storage with
   `docs/runbooks/proxmox-media-storage.md`.
2. Configure, reboot, and verify the Proxmox host with
   `docs/runbooks/proxmox-gpu-passthrough.md`.
3. Review the copied Terraform variables. Confirm the media disk allocation,
   VM ID, address, template ID, and SSH public key.
4. Apply Terraform through the platform procedure.
5. Run the dedicated playbook from `ansible/`:

   ```bash
   ansible-playbook playbooks/media.yml --limit media-01
   ```

The playbook installs the Debian baseline, Docker, and node exporter. It creates
root-owned paths at `/opt/compose/media`, `/srv/media`, and `/etc/media`. It
also creates an empty `/etc/media/secrets.env` file owned by `root:root` with
mode `0600`.

The playbook also creates the `jellyfin` system account, adds it to the
`render` group, and requires `/dev/dri/renderD128` to exist. It grants the
`render` group access to that device. See the GPU passthrough runbook for host,
Guest, and Jellyfin hardware acceleration verification.

The playbook does not start acquisition services and does not supply provider
credentials. Add runtime secrets to `/etc/media/secrets.env` through an
approved external process. Do not commit the file or its values.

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

These commands do not prove that the Guest is reachable, that the media disk
has enough physical backing, or that GPU passthrough works.

## Live verification

After an approved apply, verify that Docker and node exporter are running. Also
verify that Prometheus reports `192.168.1.6:9100` as up. Inspect the attached
media disk before any filesystem or mount operation. This foundation does not
partition, format, or mount the Guest disk.
