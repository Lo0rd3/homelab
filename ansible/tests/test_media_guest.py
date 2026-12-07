import unittest
from ipaddress import ip_address, ip_network
from pathlib import Path

from jinja2 import Environment, StrictUndefined
import yaml


ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent


def role_tasks(role):
    return "\n".join(path.read_text() for path in
                     sorted((ROOT / "roles" / role / "tasks").glob("*.yml")))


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
        tasks = role_tasks("media_guest")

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
        tasks = role_tasks("media_guest")
        compose = (
            ROOT / "roles/media_guest/templates/compose.yml.j2"
        ).read_text()

        self.assertIn("media_guest_render_device:", defaults)
        self.assertIn("group: render", tasks)
        self.assertIn("media_guest_render_device", tasks)
        self.assertIn("devices:", compose)
        self.assertIn("group_add:", compose)
        self.assertIn("getent_group['render'][1]", compose)

    def test_media_role_boots_a_kernel_with_intel_drm_support(self):
        defaults = (ROOT / "roles/media_guest/defaults/main.yml").read_text()
        tasks = role_tasks("media_guest")
        runbook = (REPO_ROOT / "docs/runbooks/media-01.md").read_text()

        self.assertIn("media_guest_kernel_package: linux-image-amd64", defaults)
        self.assertIn("GRUB_DEFAULT=saved", tasks)
        self.assertIn("GRUB_SAVEDEFAULT=false", tasks)
        self.assertIn("grub-set-default", tasks)
        self.assertIn("ansible.builtin.reboot", tasks)
        self.assertIn("ansible_facts['kernel'] is search('cloud')", tasks)
        self.assertIn("Debian kernel package", runbook)

    def test_library_services_use_pinned_images_and_one_media_mount(self):
        defaults = (ROOT / "roles/media_library/defaults/main.yml").read_text()
        compose = (
            ROOT / "roles/media_library/templates/compose.yml.j2"
        ).read_text()

        self.assertRegex(
            defaults,
            r"media_library_sonarr_image: [^\s]+:[0-9][^\s]*",
        )
        self.assertRegex(
            defaults,
            r"media_library_radarr_image: [^\s]+:[0-9][^\s]*",
        )
        self.assertEqual(compose.count("{{ media_library_data_root }}:/data"), 3)
        self.assertNotIn("/data/downloads/incomplete:/", compose)
        self.assertIn("media_library_listen_address }}:", compose)
        self.assertIn(
            "media_library_compose_directory: /opt/compose/media-library",
            defaults,
        )
        tasks = role_tasks("media_library")
        self.assertIn("media_library_require_data_mount", tasks)
        self.assertIn("ansible_facts['mounts']", tasks)

    def test_administrative_routes_keep_lan_and_tailscale_source_limits(self):
        proxy = (
            ROOT / "inventories/homelab/host_vars/proxy-01/main.yml"
        ).read_text()
        for name in (
            "sonarr.idios", "radarr.idios", "prowlarr.idios", "bazarr.idios",
            "qbittorrent.idios",
        ):
            route = proxy.split(f"server_name: {name}", 1)[1].split(
                "\n  - server_name:", 1
            )[0]
            self.assertIn("192.168.1.0/24", route)
            self.assertIn("100.64.0.0/10", route)
            self.assertNotIn("auth_basic", route)

    def test_guest_firewall_limits_published_ports_to_the_proxy_before_docker(self):
        defaults = (ROOT / "roles/media_guest/defaults/main.yml").read_text()
        firewall = (
            ROOT / "roles/media_guest/templates/media-proxy-firewall.sh.j2"
        ).read_text()
        media_host_vars = (
            ROOT / "inventories/homelab/host_vars/media-01.yml"
        ).read_text()
        unit = (
            ROOT / "roles/media_guest/templates/media-proxy-firewall.service.j2"
        ).read_text()

        for port in ("8096", "5055", "8989", "7878", "9696", "6767", "8086"):
            self.assertIn(f"- {port}", defaults)
        self.assertIn(
            "--ctstate ESTABLISHED,RELATED -j RETURN",
            firewall,
        )
        self.assertIn("-s {{ media_guest_proxy_address }}", firewall)
        self.assertIn("-s {{ media_service_seerr_ip }}", firewall)
        self.assertIn("port | int in media_service_seerr_api_ports", firewall)
        self.assertIn("--ctorigdstport {{ port }} -j DROP", firewall)
        self.assertIn("Before=docker.service", unit)
        self.assertIn("media_service_docker_subnet: 172.19.0.0/16", media_host_vars)
        self.assertIn("media_service_seerr_ip: 172.19.0.2", media_host_vars)

    def test_seerr_has_a_stable_address_on_its_private_compose_network(self):
        compose = (
            ROOT / "roles/media_guest/templates/compose.yml.j2"
        ).read_text()

        self.assertIn('ipv4_address: "{{ media_service_seerr_ip }}"', compose)
        self.assertIn('subnet: "{{ media_service_docker_subnet }}"', compose)

    def test_dynamic_address_pool_excludes_seerr_static_address(self):
        variables = yaml.safe_load(
            (ROOT / "roles/media_guest/defaults/main.yml").read_text()
        )
        variables.update(yaml.safe_load(
            (ROOT / "inventories/homelab/host_vars/media-01.yml").read_text()
        ))
        variables["ansible_facts"] = {"getent_group": {"render": ["x", "109"]}}
        template = (
            ROOT / "roles/media_guest/templates/compose.yml.j2"
        ).read_text()
        compose = yaml.safe_load(
            Environment(undefined=StrictUndefined).from_string(template).render(
                variables
            )
        )
        network = compose["networks"]["default"]["ipam"]["config"][0]
        subnet = ip_network(network["subnet"])
        self.assertIn("ip_range", network)
        dynamic_pool = ip_network(network["ip_range"])
        seerr_address = ip_address(
            compose["services"]["seerr"]["networks"]["default"]["ipv4_address"]
        )

        self.assertEqual(str(seerr_address), "172.19.0.2")
        self.assertIn(seerr_address, subnet)
        self.assertTrue(dynamic_pool.subnet_of(subnet))
        self.assertNotIn(seerr_address, dynamic_pool)

    def test_media_layout_keeps_import_paths_on_one_filesystem(self):
        defaults = (ROOT / "roles/media_library/defaults/main.yml").read_text()

        for path in (
            "/srv/media/movies",
            "/srv/media/tv",
            "/srv/media/downloads/complete/movies",
            "/srv/media/downloads/complete/tv",
            "/srv/media/downloads/incomplete",
        ):
            self.assertIn(path, defaults)

        jellyfin_compose = (
            ROOT / "roles/media_guest/templates/compose.yml.j2"
        ).read_text()
        self.assertIn("/srv/media/movies:/media/movies:ro", jellyfin_compose)
        self.assertIn("/srv/media/tv:/media/tv:ro", jellyfin_compose)
        self.assertNotIn("/srv/media/downloads", jellyfin_compose)

    def test_bootstrap_contract_has_hevc_caps_and_no_integrations(self):
        bootstrap = (
            ROOT / "roles/media_library/templates/bootstrap.py.j2"
        ).read_text()

        self.assertIn("1080p HEVC", bootstrap)
        self.assertIn("8192", bootstrap)
        self.assertIn("3072", bootstrap)
        self.assertIn('profile["minFormatScore"] = 100', bootstrap)
        self.assertIn('settings["copyUsingHardlinks"] = True', bootstrap)
        self.assertIn("2160p", bootstrap)
        for forbidden in (
            "downloadclient",
            "indexer",
            "provider",
            "tracker",
            "account",
        ):
            self.assertNotIn(forbidden, bootstrap.lower())

    def test_runbook_documents_import_and_storage_validation(self):
        runbook = (REPO_ROOT / "docs/runbooks/media-01.md").read_text()

        self.assertIn("/data/downloads/complete/movies", runbook)
        self.assertIn("/data/downloads/complete/tv", runbook)
        self.assertIn("/data/downloads/incomplete", runbook)
        self.assertIn("hard-link", runbook)
        self.assertIn("1080p HEVC", runbook)
        self.assertIn("8 GiB", runbook)
        self.assertIn("3 GiB", runbook)
        self.assertIn("no indexers", runbook.lower())

    def test_runbook_documents_example_disk_size_and_no_service_start(self):
        runbook = (REPO_ROOT / "docs/runbooks/media-01.md").read_text()

        self.assertIn("100 GiB", runbook)
        self.assertIn("example allocation", runbook)
        self.assertIn("does not start", runbook)
        self.assertIn("0600", runbook)


if __name__ == "__main__":
    unittest.main()
