# Proxmox media storage

This procedure prepares the approved SanDisk USB SSD as the dedicated `media`
Proxmox storage. The storage holds virtual-disk images for the Media Service.
It does not alter the existing Proxmox root storage or existing Guests.

## Destructive-data warning

The playbook runs `wipefs`, recreates the partition table, and formats the
approved disk. It destroys every file and partition on that disk. Confirm the
device identifier, model, serial number, and size at the Proxmox console before
you run it. Do not use `/dev/sdX` because that address can change after reboot.

## Preparation

1. Connect the approved SanDisk USB SSD to `prox`.
2. At the Proxmox console, list its persistent identifiers:

   ```bash
   ls -l /dev/disk/by-id/ | grep SanDisk
   lsblk --output NAME,SERIAL,MODEL,SIZE,TRAN,TYPE,MOUNTPOINTS
   ```

3. Select the whole-disk identifier that begins with
   `/dev/disk/by-id/usb-SanDisk_` or `/dev/disk/by-id/ata-SanDisk_`. Do not
   select its `-part1` identifier.
4. Confirm that `lsblk` reports the approved SSD's expected model, serial
   number, and capacity. Confirm that it has no mountpoint.

## Apply

Run this dedicated playbook from `ansible/`. Repeat the exact identifier in
both variables. The repeated value is the destructive-operation confirmation.

```bash
ansible-playbook playbooks/proxmox-media-storage.yml \
  -e 'proxmox_media_storage_device=/dev/disk/by-id/usb-SanDisk_REPLACE_WITH_APPROVED_IDENTIFIER' \
  -e 'proxmox_media_storage_confirm_device=/dev/disk/by-id/usb-SanDisk_REPLACE_WITH_APPROVED_IDENTIFIER'
```

The playbook refuses an identifier outside `/dev/disk/by-id/`, a value that
does not identify a SanDisk disk, a confirmation mismatch, or a disk that
backs the Proxmox root filesystem. It creates one GPT partition, formats it as
ext4 with the `media` label, mounts it at `/mnt/pve/media` through `/etc/fstab`,
and registers it as Proxmox storage named `media`.

Before erasure, the role runs read-only help or version probes for `wipefs`,
`parted`, `partprobe`, `mkfs.ext4`, `blkid`, `pvesm`, and `grep`. It requires
`blkid` help to advertise `--match-tag` and checks help for both Proxmox storage
status and registration. A missing utility or failed probe stops the playbook
before erasure, partitioning, or formatting.

## Offline simulation

Use the prepared Ansible controller Python environment to run the repository
tests from `ansible/`:

```bash
python -m unittest discover -s tests -v
```

CI runs the same test entrypoint. The storage simulation needs the controller's
`ansible-core` and PyYAML dependencies. It does not install dependencies or
download collections.

The simulation runs the role's assertions, conditions, and loops through
Ansible. It replaces every disk command, device inspection, mount, directory
creation, and partition wait with a controller-only fake action. The fake action
records a JSON trace and changes only temporary simulated state. Unknown modules
or commands fail rather than execute a real operation.

Tests cover missing utilities, unsupported utility probes and `blkid` options,
invalid identifiers, confirmation mismatches, non-disk devices, root-disk
protection, preparation order, and a rerun with an existing valid filesystem and
storage registration. These checks do not prove real utility compatibility,
device identity, mount persistence, or live storage health. They grant no
approval to run the playbook or contact managed infrastructure.

## Verification

At the Proxmox console, run:

```bash
findmnt /mnt/pve/media
lsblk --fs /dev/disk/by-id/usb-SanDisk_REPLACE_WITH_APPROVED_IDENTIFIER
pvesm status --storage media
grep -A4 '^dir: media$' /etc/pve/storage.cfg
```

`findmnt` must show an ext4 filesystem at `/mnt/pve/media`. `pvesm status`
must list `media` as active. The storage configuration must show the same path
and allow `images` content. The Media Service can use this storage after its
Terraform configuration exists.
