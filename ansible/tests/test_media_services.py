import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent


class MediaServicesTest(unittest.TestCase):
    def test_media_role_deploys_pinned_private_jellyfin_and_seerr_services(self):
        defaults = (ROOT / "roles/media_guest/defaults/main.yml").read_text()
        tasks = (ROOT / "roles/media_guest/tasks/main.yml").read_text()
        compose = (
            ROOT / "roles/media_guest/templates/compose.yml.j2"
        ).read_text()

        self.assertIn("jellyfin/jellyfin:12.0.0", defaults)
        self.assertIn("ghcr.io/seerr-team/seerr:v3.3.0", defaults)
        self.assertIn("media_guest_listen_address: 192.168.1.6", defaults)
        self.assertIn("media_guest_jellyfin_port: 8096", defaults)
        self.assertIn("media_guest_seerr_port: 5055", defaults)
        self.assertIn("media_guest_listen_address }}:{{ media_guest_jellyfin_port", compose)
        self.assertIn("media_guest_listen_address }}:{{ media_guest_seerr_port", compose)
        self.assertNotIn("env_file:", compose)
        self.assertNotIn("SONARR_API_KEY", compose)
        self.assertNotIn("RADARR_API_KEY", compose)
        self.assertIn("community.docker.docker_compose_v2", tasks)
        self.assertNotIn("0.0.0.0:", compose)
        self.assertNotIn("latest", defaults)

    def test_media_role_tracks_jellyfin_request_menu_link(self):
        config = (
            ROOT / "roles/media_guest/templates/jellyfin-web-config.json.j2"
        ).read_text()
        tasks = (ROOT / "roles/media_guest/tasks/main.yml").read_text()

        self.assertIn('"name": "Request media"', config)
        self.assertIn('"url": "https://requests.idios"', config)
        self.assertIn("jellyfin-web-config.json.j2", tasks)

    def test_private_dns_and_proxy_routes_are_tracked(self):
        adguard = (
            ROOT / "inventories/homelab/host_vars/adguard-01.yml"
        ).read_text()
        proxy = (
            ROOT / "inventories/homelab/host_vars/proxy-01/main.yml"
        ).read_text()

        for hostname in ("jellyfin.idios", "requests.idios"):
            self.assertIn(f"domain: {hostname}", adguard)
            self.assertIn(f"server_name: {hostname}", proxy)
        self.assertIn("upstream_url: http://192.168.1.6:8096", proxy)
        self.assertIn("upstream_url: http://192.168.1.6:5055", proxy)

    def test_runbook_covers_secure_bootstrap_and_private_access(self):
        runbook = (REPO_ROOT / "docs/runbooks/media-01.md").read_text()

        for text in (
            "dedicated Jellyfin administrator",
            "Import Jellyfin users",
            "https://jellyfin.idios",
            "https://requests.idios",
            "local certificate authority",
            "split DNS",
            "root:root",
            "0600",
        ):
            self.assertIn(text, runbook)


if __name__ == "__main__":
    unittest.main()
