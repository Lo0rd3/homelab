import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent


class ProxmoxGpuPassthroughTest(unittest.TestCase):
    def test_dedicated_playbook_limits_host_changes_to_proxmox_hosts(self):
        playbook = (ROOT / "playbooks/proxmox-gpu-passthrough.yml").read_text()

        self.assertIn("hosts: proxmox_hosts", playbook)
        self.assertIn("role: proxmox_gpu_passthrough", playbook)
        self.assertNotIn(
            "proxmox_gpu_passthrough", (ROOT / "playbooks/site.yml").read_text()
        )

    def test_role_requires_explicit_hardware_identifiers_and_confirmations(self):
        tasks = (ROOT / "roles/proxmox_gpu_passthrough/tasks/main.yml").read_text()
        defaults = (
            ROOT / "roles/proxmox_gpu_passthrough/defaults/main.yml"
        ).read_text()

        self.assertIn("proxmox_gpu_pci_address: \"\"", defaults)
        self.assertIn("proxmox_gpu_device_id: \"\"", defaults)
        self.assertIn("proxmox_gpu_iommu_group: \"\"", defaults)
        self.assertIn("proxmox_gpu_subsystem_id: \"\"", defaults)
        self.assertIn(
            "proxmox_gpu_confirm_pci_address == proxmox_gpu_pci_address", tasks
        )
        self.assertIn("proxmox_gpu_confirm_device_id == proxmox_gpu_device_id", tasks)
        self.assertIn(
            "proxmox_gpu_confirm_iommu_group == proxmox_gpu_iommu_group", tasks
        )
        self.assertIn(
            "proxmox_gpu_confirm_subsystem_id == proxmox_gpu_subsystem_id", tasks
        )
        self.assertIn(
            "proxmox_gpu_confirm_kernel_cmdline == proxmox_gpu_kernel_cmdline",
            tasks,
        )
        self.assertIn("proxmox_gpu_confirm_reboot", tasks)

    def test_role_checks_the_device_and_iommu_group_before_host_changes(self):
        tasks = (ROOT / "roles/proxmox_gpu_passthrough/tasks/main.yml").read_text()

        self.assertIn("lspci", tasks)
        self.assertIn("iommu_group", tasks)
        self.assertIn("8086:", tasks)
        self.assertLess(
            tasks.index("name: Verify selected Intel GPU identity"),
            tasks.index("name: Configure VFIO modules"),
        )

    def test_role_refuses_a_shared_iommu_group_before_creating_a_mapping(self):
        tasks = (ROOT / "roles/proxmox_gpu_passthrough/tasks/main.yml").read_text()

        self.assertIn("Read every device in the selected IOMMU group", tasks)
        self.assertIn("Verify selected GPU is isolated in its IOMMU group", tasks)
        self.assertIn("proxmox_gpu_group_devices.stdout_lines == [proxmox_gpu_pci_address]", tasks)
        self.assertLess(
            tasks.index("name: Verify selected GPU is isolated in its IOMMU group"),
            tasks.index("name: Create named PCI resource mapping"),
        )

    def test_role_configures_iommu_vfio_and_named_pci_mapping(self):
        tasks = (ROOT / "roles/proxmox_gpu_passthrough/tasks/main.yml").read_text()
        handlers = (
            ROOT / "roles/proxmox_gpu_passthrough/handlers/main.yml"
        ).read_text()
        role = tasks + handlers

        self.assertIn("/etc/modules-load.d/vfio.conf", role)
        self.assertIn("/etc/modprobe.d/vfio.conf", role)
        self.assertIn("update-initramfs", role)
        self.assertIn("proxmox-boot-tool", role)
        self.assertIn("update-grub", role)
        self.assertIn("/cluster/mapping/pci", role)

    def test_role_verifies_proxmox_string_encoded_mapping_records(self):
        tasks = (ROOT / "roles/proxmox_gpu_passthrough/tasks/main.yml").read_text()
        verification = tasks.split(
            "name: Verify named PCI resource mapping", 1
        )[1]

        self.assertIn("proxmox_gpu_mapping.stdout | from_json)['map']", verification)
        self.assertNotIn(")['map'] | from_json", verification)
        self.assertIn("'node=' ~ inventory_hostname", verification)
        self.assertIn("'path=' ~ proxmox_gpu_pci_address", verification)
        self.assertIn("'subsystem-id=' ~ proxmox_gpu_subsystem_id", verification)
        self.assertNotIn("selectattr('node'", verification)

    def test_runbook_covers_preflight_reboot_verification_and_rollback(self):
        runbook = (
            REPO_ROOT / "docs/runbooks/proxmox-gpu-passthrough.md"
        ).read_text()

        for heading in ("## Preflight", "## Reboot", "## Verification", "## Rollback"):
            self.assertIn(heading, runbook)


if __name__ == "__main__":
    unittest.main()
