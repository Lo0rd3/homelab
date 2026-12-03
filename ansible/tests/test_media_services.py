import unittest
from pathlib import Path

from jinja2 import Environment
import yaml


ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent


class MediaServicesTest(unittest.TestCase):
    def test_library_compose_contains_only_current_services_and_removes_orphans(self):
        defaults = yaml.safe_load(
            (ROOT / "roles/media_library/defaults/main.yml").read_text()
        )
        template = (ROOT / "roles/media_library/templates/compose.yml.j2").read_text()
        compose = yaml.safe_load(Environment().from_string(template).render(defaults))
        self.assertEqual(
            set(compose["services"]),
            {"sonarr", "radarr", "prowlarr", "byparr", "bazarr", "qbittorrent"},
        )
        tasks = yaml.safe_load(
            (ROOT / "roles/media_library/tasks/main.yml").read_text()
        )
        deployment = next(
            task["community.docker.docker_compose_v2"]
            for task in tasks
            if "community.docker.docker_compose_v2" in task
        )
        self.assertTrue(deployment["remove_orphans"])

    def test_acquisition_and_subtitle_services_are_pinned_and_unconfigured(self):
        defaults = (
            ROOT / "roles/media_library/defaults/main.yml"
        ).read_text()
        compose = (
            ROOT / "roles/media_library/templates/compose.yml.j2"
        ).read_text()

        for service in ("prowlarr", "bazarr", "qbittorrent", "byparr"):
            self.assertIn(f"media_library_{service}_image:", defaults)
            self.assertRegex(
                defaults,
                rf"media_library_{service}_image: [^\s]+:v?[0-9][^\s]*",
            )
            self.assertIn(f"  {service}:", compose)
        for forbidden in ("provider", "indexer", "tracker", "account", "credential"):
            self.assertNotIn(forbidden, compose.lower())
        self.assertIn("media_library_listen_address }}:", compose)
        self.assertNotIn("0.0.0.0:", compose)
        self.assertNotIn("latest", defaults)

    def test_byparr_is_pinned_and_reachable_only_from_prowlarr(self):
        defaults = (
            ROOT / "roles/media_library/defaults/main.yml"
        ).read_text()
        compose = (
            ROOT / "roles/media_library/templates/compose.yml.j2"
        ).read_text()

        self.assertIn(
            "media_library_byparr_image: ghcr.io/thephaseless/byparr:3.1.1",
            defaults,
        )

        prowlarr = compose.split("  prowlarr:", 1)[1].split("  byparr:", 1)[0]
        self.assertIn("      - default", prowlarr)
        self.assertIn("      - byparr", prowlarr)

        byparr = compose.split("  byparr:", 1)[1].split("  bazarr:", 1)[0]
        self.assertIn("image: {{ media_library_byparr_image }}", byparr)
        self.assertNotIn("ports:", byparr)
        self.assertIn("      - byparr", byparr)
        self.assertIn("cap_drop:", byparr)
        self.assertIn("no-new-privileges:true", byparr)
        self.assertIn('shm_size: "1gb"', byparr)
        self.assertIn("mem_limit: 2g", byparr)
        self.assertIn('cpus: "1.0"', byparr)
        self.assertIn("      interval: 15s", byparr)
        self.assertIn("      start_period: 4m", byparr)
        tasks = (
            ROOT / "roles/media_library/tasks/main.yml"
        ).read_text()
        self.assertIn("    wait_timeout: 360", tasks)
        self.assertNotIn("8191:", compose)
        self.assertIn("networks:\n  default:\n  byparr:", compose)

    def test_private_admin_routes_keep_source_limits_and_app_login(self):
        adguard = (
            ROOT / "inventories/homelab/host_vars/adguard-01.yml"
        ).read_text()
        proxy = (
            ROOT / "inventories/homelab/host_vars/proxy-01/main.yml"
        ).read_text()
        template = (
            ROOT / "roles/nginx/templates/reverse-proxy.conf.j2"
        ).read_text()
        defaults = (ROOT / "roles/media_library/defaults/main.yml").read_text()
        runbook = (REPO_ROOT / "docs/runbooks/media-01.md").read_text()

        for hostname in ("sonarr.idios", "radarr.idios", "prowlarr.idios",
                         "bazarr.idios", "qbittorrent.idios"):
            self.assertIn(f"domain: {hostname}", adguard)
            self.assertIn(f"server_name: {hostname}", proxy)
        self.assertIn("auth_basic", template)
        self.assertIn("auth_basic_user_file", template)
        self.assertIn("deny all", template)
        self.assertIn("100.64.0.0/10", proxy)
        self.assertIn("192.168.1.0/24", proxy)
        self.assertNotIn("nginx_media_admin_htpasswd_path", proxy)
        self.assertIn("authorized application settings", defaults)
        self.assertIn("application's own login", runbook)
        self.assertIn("Portuguese (Portugal)", runbook)
        proxy_admin_routes = proxy.split("nginx_vhosts:", 1)[1]
        for hostname in ("sonarr.idios", "radarr.idios", "prowlarr.idios",
                         "bazarr.idios", "qbittorrent.idios"):
            route = proxy_admin_routes.split(f"server_name: {hostname}", 1)[1]
            route = route.split("- server_name:", 1)[0]
            self.assertIn("192.168.1.0/24", route)
            self.assertIn("100.64.0.0/10", route)
            self.assertNotIn("auth_basic", route)
        firewall = (
            ROOT / "roles/media_library/templates/restrict-admin-ports.sh.j2"
        ).read_text()
        self.assertIn("DOCKER-USER", firewall)
        self.assertIn("192.168.1.3/32", firewall)
        for port in ("6767", "7878", "8086", "8989", "9696"):
            self.assertIn(port, firewall)

    def test_proxy_renders_source_limits_without_basic_authentication(self):
        template = (
            ROOT / "roles/nginx/templates/reverse-proxy.conf.j2"
        ).read_text()
        rendered = Environment().from_string(template).render(
            nginx_vhosts=[
                {
                    "server_name": "sonarr.idios",
                    "upstream_url": "http://192.168.1.6:8989",
                    "allow_sources": ["192.168.1.0/24", "100.64.0.0/10"],
                }
            ],
            nginx_tls_certificate_path="/etc/nginx/secrets/idios.crt",
            nginx_tls_private_key_path="/etc/nginx/secrets/idios.key",
        )

        self.assertIn("allow 192.168.1.0/24;", rendered)
        self.assertIn("allow 100.64.0.0/10;", rendered)
        self.assertIn("deny all;", rendered)
        self.assertNotIn("auth_basic", rendered)

    def test_admin_firewall_allows_only_proxy_to_published_ports(self):
        firewall = (
            ROOT / "roles/media_library/templates/restrict-admin-ports.sh.j2"
        ).read_text()
        self.assertNotIn("172.16.0.0/12", firewall)
        self.assertLess(
            firewall.index("--ctstate ESTABLISHED,RELATED -j RETURN"),
            firewall.index("for port in"),
        )
        self.assertRegex(
            firewall,
            r"iptables -A MEDIA-ADMIN-INGRESS -p tcp -s 192\.168\.1\.3/32 \\\n"
            r"\s+-m conntrack --ctorigdstport \"\$port\" -j RETURN",
        )
        self.assertRegex(
            firewall,
            r"iptables -A MEDIA-ADMIN-INGRESS -p tcp -m conntrack \\\n"
            r"\s+--ctorigdstport \"\$port\" -j DROP",
        )
        proxy_firewall = (
            ROOT / "roles/media_guest/templates/media-proxy-firewall.sh.j2"
        ).read_text()
        self.assertNotIn("172.16.0.0/12", proxy_firewall)
        self.assertIn("-s {{ media_service_seerr_ip }}", proxy_firewall)
        self.assertRegex(
            firewall,
            r"-s \"\{\{ media_service_seerr_ip \}\}\" \\\n"
            r"\s+-m conntrack --ctorigdstport \"\$port\" -j RETURN",
        )

    def test_media_role_deploys_pinned_private_jellyfin_and_seerr_services(self):
        defaults = (ROOT / "roles/media_guest/defaults/main.yml").read_text()
        tasks = (ROOT / "roles/media_guest/tasks/main.yml").read_text()
        compose = (
            ROOT / "roles/media_guest/templates/compose.yml.j2"
        ).read_text()

        self.assertIn("jellyfin/jellyfin:12.4", defaults)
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
