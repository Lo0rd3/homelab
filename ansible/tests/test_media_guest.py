import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent


class MediaGuestTest(unittest.TestCase):
    def test_inventory_and_playbook_configure_media_guest_foundation(self):
        inventory = (ROOT / "inventories/homelab/hosts.yml").read_text()
        playbook = (ROOT / "playbooks/media.yml").read_text()

        self.assertIn("media-01:", inventory)
        self.assertIn("ansible_host: 192.168.1.6", inventory)
        self.assertIn("hosts: media", playbook)
        self.assertIn("role: baseline", playbook)
        self.assertIn("role: docker", playbook)
        self.assertIn("role: media_guest", playbook)
        self.assertIn("role: node_exporter", playbook)

    def test_media_role_creates_runtime_directories_and_root_owned_secret(self):
        defaults = (ROOT / "roles/media_guest/defaults/main.yml").read_text()
        tasks = (ROOT / "roles/media_guest/tasks/main.yml").read_text()

        self.assertIn("media_guest_runtime_secret_file:", defaults)
        self.assertIn("owner: root", tasks)
        self.assertIn("group: root", tasks)
        self.assertIn("mode: '0600'", tasks)
        self.assertIn("community.docker.docker_compose_v2", tasks)
        self.assertNotIn("provider", defaults.lower())

    def test_media_guest_is_a_monitored_docker_host(self):
        inventory = (ROOT / "inventories/homelab/hosts.yml").read_text()
        monitoring = (
            ROOT / "inventories/homelab/group_vars/monitoring.yml"
        ).read_text()
        monitoring_runbook = (
            REPO_ROOT / "docs/runbooks/monitoring-01.md"
        ).read_text()

        self.assertIn("media-01: {}", inventory)
        self.assertIn("192.168.1.6:9100", monitoring)
        self.assertIn("192.168.1.6:9100", monitoring_runbook)

    def test_media_role_grants_the_jellyfin_group_render_device_access(self):
        defaults = (ROOT / "roles/media_guest/defaults/main.yml").read_text()
        tasks = (ROOT / "roles/media_guest/tasks/main.yml").read_text()
        compose = (
            ROOT / "roles/media_guest/templates/compose.yml.j2"
        ).read_text()

        self.assertIn("media_guest_render_device:", defaults)
        self.assertIn("group: render", tasks)
        self.assertIn("media_guest_render_device", tasks)
        self.assertIn("devices:", compose)
        self.assertIn("group_add:", compose)
        self.assertIn("getent_group['render'][1]", compose)

    def test_runbook_documents_example_disk_size_and_no_service_start(self):
        runbook = (REPO_ROOT / "docs/runbooks/media-01.md").read_text()

        self.assertIn("100 GiB", runbook)
        self.assertIn("example allocation", runbook)
        self.assertIn("does not start", runbook)
        self.assertIn("0600", runbook)


if __name__ == "__main__":
    unittest.main()
