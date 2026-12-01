# Proxmox Intel GPU passthrough

This procedure isolates the approved Intel UHD 630 on `prox`, registers a named
Proxmox PCI mapping, and attaches that mapping to `media-01`. The role does not
choose a PCI address or device ID. It does not reboot the Proxmox host.

The host loses access to the selected GPU after the reboot. Use the Proxmox
console or another tested management path. Do not continue if the selected GPU
is required for host console recovery.

## Preflight

1. Enable Intel VT-d in the system firmware.
2. At the Proxmox console, identify the display controller:

   ```bash
   lspci -Dnn | grep -E 'VGA compatible controller|Display controller'
   ```

3. Record the full PCI address and bracketed vendor and device ID. The vendor
   must be `8086`. Do not copy the example mapping name as a PCI address or
   infer the device ID from the UHD 630 model name.
4. Confirm the selected device is not assigned to another Guest:

   ```bash
   grep -R 'hostpci' /etc/pve/qemu-server/
   ```

5. Identify the boot method and capture the current kernel command line:

   ```bash
   proxmox-boot-tool status
   grep '^GRUB_CMDLINE_LINUX_DEFAULT=' /etc/default/grub
   cat /etc/kernel/cmdline
   ```

   Use `grub` only when `/etc/default/grub` is the active configuration. Use
   `proxmox-boot-tool` only when `/etc/kernel/cmdline` is active. Build the full
   replacement command line from the active value, then add
   `intel_iommu=on iommu=pt`. Keep every existing argument.

6. Create an untracked variables file outside the repository. Replace every
   placeholder with the values copied from the host:

   ```yaml
   proxmox_gpu_pci_address: "REPLACE_WITH_FULL_PCI_ADDRESS"
   proxmox_gpu_device_id: "8086:REPLACE_WITH_DEVICE_ID"
   proxmox_gpu_confirm_pci_address: "REPEAT_FULL_PCI_ADDRESS"
   proxmox_gpu_confirm_device_id: "8086:REPEAT_DEVICE_ID"
   proxmox_gpu_mapping_name: "media-intel-uhd-630"
   proxmox_gpu_create_mapping: false
   proxmox_gpu_iommu_group: ""
   proxmox_gpu_subsystem_id: ""
   proxmox_gpu_confirm_iommu_group: ""
   proxmox_gpu_confirm_subsystem_id: ""
   proxmox_gpu_boot_method: "REPLACE_WITH_grub_OR_proxmox-boot-tool"
   proxmox_gpu_kernel_cmdline: "REPLACE_WITH_COMPLETE_APPROVED_COMMAND_LINE"
   proxmox_gpu_confirm_kernel_cmdline: "REPEAT_COMPLETE_APPROVED_COMMAND_LINE"
   proxmox_gpu_confirm_reboot: "I understand the Proxmox host must reboot"
   ```

7. Run the role's read-only checks from `ansible/`:

   ```bash
   ansible-playbook playbooks/proxmox-gpu-passthrough.yml \
     --tags preflight \
     -e @/path/outside/repository/proxmox-gpu-passthrough.yml
   ```

The checks require an Intel display controller at the exact PCI address and
with the exact device ID. They also require matching confirmation values and an
existing boot configuration file. An IOMMU group may not appear until the first
reboot with IOMMU enabled.

## Configure the host

Run the dedicated host playbook:

```bash
ansible-playbook playbooks/proxmox-gpu-passthrough.yml \
  -e @/path/outside/repository/proxmox-gpu-passthrough.yml
```

The role configures VFIO, writes the approved kernel command line, and rebuilds
the initramfs and boot entries. The first run does not create the PCI mapping
because a complete mapping requires post-reboot IOMMU data. Do not add this role
to `site.yml`.

## Reboot

Schedule an outage for every Guest on `prox`. Shut down or migrate the Guests
through the approved Proxmox procedure, then reboot the Proxmox host from its
console. The role never reboots it.

Do not apply the Terraform PCI attachment before the host returns, passes the
host verification below, and has a complete named mapping.

## Verification

On the Proxmox console, substitute the confirmed values:

```bash
cat /proc/cmdline
dmesg | grep -Ei 'DMAR|IOMMU'
readlink /sys/bus/pci/devices/REPLACE_WITH_FULL_PCI_ADDRESS/iommu_group
lspci -Dnnk -s REPLACE_WITH_FULL_PCI_ADDRESS
```

The kernel command line must contain `intel_iommu=on iommu=pt`. The device must
have an IOMMU group and use `vfio-pci`.

List every device in the selected IOMMU group:

```bash
ls -l /sys/kernel/iommu_groups/REPLACE_WITH_GROUP_NUMBER/devices/
```

Do not attach the mapping if the group contains another device that the host or
another Guest still needs.

Collect the mapping properties from sysfs. Substitute the confirmed PCI
address:

```bash
basename "$(readlink -f /sys/bus/pci/devices/REPLACE_WITH_FULL_PCI_ADDRESS/iommu_group)"
cat /sys/bus/pci/devices/REPLACE_WITH_FULL_PCI_ADDRESS/subsystem_vendor
cat /sys/bus/pci/devices/REPLACE_WITH_FULL_PCI_ADDRESS/subsystem_device
```

Remove the `0x` prefixes from the subsystem values and join them as
`vendor:device`. Update the untracked variables file with the exact IOMMU group
and subsystem ID, repeat both confirmation values, and set:

```yaml
proxmox_gpu_create_mapping: true
```

Run the preflight command again. It compares all supplied mapping properties
with sysfs. Then run the full host playbook again. The role creates the
`media-intel-uhd-630` mapping with the node, PCI address, vendor and device ID,
IOMMU group, and subsystem ID. Confirm all fields:

```bash
pvesh get /cluster/mapping/pci/media-intel-uhd-630
```

Review and apply Terraform through the platform procedure. The tracked
`media-01` example attaches the mapping as `hostpci0`. This step stops and
starts the Guest when Proxmox requires it.

After the Guest starts, run the Media Service playbook. Then verify inside
`media-01`:

```bash
lspci -nn | grep -E 'VGA compatible controller|Display controller'
ls -l /dev/dri/renderD128
```

Check Jellyfin's access inside the container. Its account exists inside the
container, not as a Guest account:

```bash
sudo docker compose -f /opt/compose/media/compose.yml exec jellyfin id
sudo docker compose -f /opt/compose/media/compose.yml exec jellyfin \
  test -r /dev/dri/renderD128
```

The render device must exist with group `render`. The Jellyfin container must
receive the Guest's `render` group ID and must be able to read the device.
Select Intel Quick Sync with `/dev/dri/renderD128` in Jellyfin's playback
transcoding settings.

## Rollback

Keep console access throughout rollback.

1. Shut down `media-01`.
2. Remove `pci_mapping` from the `media-01` Terraform input and apply that
   reviewed change.
3. Delete the named mapping:

   ```bash
   pvesh delete /cluster/mapping/pci/media-intel-uhd-630
   ```

4. Remove `/etc/modules-load.d/vfio.conf` and `/etc/modprobe.d/vfio.conf`.
5. Restore the exact kernel command line captured during preflight.
6. Rebuild the applicable boot files:

   ```bash
   update-initramfs -u -k all
   update-grub
   ```

   For a `proxmox-boot-tool` host, run `proxmox-boot-tool refresh` instead of
   `update-grub`.

7. Reboot the Proxmox host during an approved outage.
8. Confirm `lspci -Dnnk` reports the expected host driver for the GPU before
   starting `media-01`.
