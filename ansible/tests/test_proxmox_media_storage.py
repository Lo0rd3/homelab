import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ProxmoxMediaStorageTest(unittest.TestCase):
    def test_dedicated_playbook_limits_the_destructive_role_to_proxmox_hosts(self):
        playbook = (ROOT / "playbooks/proxmox-media-storage.yml").read_text()

        self.assertIn("hosts: proxmox_hosts", playbook)
        self.assertIn("role: proxmox_media_storage", playbook)
        self.assertNotIn("proxmox_media_storage", (ROOT / "playbooks/site.yml").read_text())

    def test_role_requires_a_persistent_device_identifier_and_confirmation(self):
        tasks = (ROOT / "roles/proxmox_media_storage/tasks/main.yml").read_text()

        self.assertIn("proxmox_media_storage_device is match('^/dev/disk/by-id/')", tasks)
        self.assertIn("proxmox_media_storage_device is not match('.*-part[0-9]+$')", tasks)
        self.assertIn(
            "proxmox_media_storage_confirm_device == proxmox_media_storage_device",
            tasks,
        )
        self.assertLess(
            tasks.index("name: Confirm approved media device can be resolved"),
            tasks.index("name: Erase approved media device signatures"),
        )

    def test_role_refuses_a_partition_or_non_disk_block_device(self):
        tasks = (ROOT / "roles/proxmox_media_storage/tasks/main.yml").read_text()

        self.assertIn("name: Read approved media device type", tasks)
        self.assertIn("proxmox_media_storage_device_type.stdout == 'disk'", tasks)
        self.assertLess(
            tasks.index("name: Assert approved media device is a whole disk"),
            tasks.index("name: Erase approved media device signatures"),
        )

    def test_role_checks_disk_utilities_before_erasing_signatures(self):
        tasks = (ROOT / "roles/proxmox_media_storage/tasks/main.yml").read_text()
        preflight = tasks.index(
            "name: Validate media storage utilities before destructive operations"
        )
        erase = tasks.index("name: Erase approved media device signatures")

        self.assertLess(preflight, erase)
        for utility in ("wipefs", "parted", "partprobe", "mkfs.ext4", "blkid", "pvesm"):
            self.assertIn(utility, tasks[preflight:erase])

    def test_role_uses_supported_blkid_match_tag_option(self):
        tasks = (ROOT / "roles/proxmox_media_storage/tasks/main.yml").read_text()

        self.assertEqual(tasks.count("      - --match-tag"), 3)
        self.assertNotIn("      - --tag\n", tasks)

    def test_role_verifies_storage_with_supported_proxmox_commands(self):
        tasks = (ROOT / "roles/proxmox_media_storage/tasks/main.yml").read_text()
        runbook = (ROOT.parent / "docs/runbooks/proxmox-media-storage.md").read_text()
        verification = tasks.split(
            "name: Read Proxmox media storage configuration", 1
        )[1]

        self.assertIn("      - status", verification)
        self.assertIn("/etc/pve/storage.cfg", verification)
        self.assertNotIn("      - config\n", verification)
        self.assertNotIn("pvesm config media", runbook)

    def test_role_creates_a_persistent_ext4_mount_and_proxmox_storage(self):
        tasks = (ROOT / "roles/proxmox_media_storage/tasks/main.yml").read_text()
        defaults = (ROOT / "roles/proxmox_media_storage/defaults/main.yml").read_text()

        self.assertIn("mkfs.ext4", tasks)
        self.assertIn("name: Wait for persistent media partition identifier", tasks)
        self.assertIn("ansible.posix.mount", tasks)
        self.assertIn("pvesm", tasks)
        self.assertIn("proxmox_media_storage_name: media", defaults)
        self.assertIn("proxmox_media_storage_mount_path: /mnt/pve/media", defaults)


if __name__ == "__main__":
    unittest.main()
