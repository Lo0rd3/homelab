"""Offline rendered configuration and application-entrypoint contracts."""

import json
from pathlib import Path
import tomllib
import unittest

from jinja2 import Environment, StrictUndefined
import yaml

import test_autobrr_admission as admission
from test_media_applications import selected_tasks


ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/media_library"


def variables():
    return yaml.safe_load((ROLE / "defaults/main.yml").read_text())


def render(name, values):
    return Environment(undefined=StrictUndefined).from_string(
        (ROLE / "templates" / name).read_text()
    ).render(values)


class AutobrrConfigurationTest(unittest.TestCase):
    def test_backup_installation_keeps_admission_executable_directory_traversable(self):
        role = ROOT / "roles/backup_source_export"
        values = yaml.safe_load((role / "defaults/main.yml").read_text())
        tasks = yaml.safe_load((role / "tasks/main.yml").read_text())
        environment = Environment(undefined=StrictUndefined)
        environment.filters["dirname"] = lambda value: str(Path(value).parent)
        modes = {}
        for task in tasks:
            action = task.get("ansible.builtin.file", {})
            if action.get("state") != "directory" or "loop" not in task:
                continue
            for item in task["loop"]:
                if isinstance(item, dict):
                    item = {key: environment.from_string(value).render(values)
                            for key, value in item.items()}
                else:
                    item = environment.from_string(item).render(values)
                context = {**values, "item": item}
                path = environment.from_string(action["path"]).render(context)
                mode = environment.from_string(action["mode"]).render(context)
                modes[path] = int(mode, 8)
        self.assertTrue(modes["/usr/local/libexec"] & 0o001,
                        "The non-root admission service must traverse /usr/local/libexec")
        self.assertEqual(modes["/var/lib/homelab-backup/exports"], 0o700)

    def test_dns_update_entrypoint_selects_only_authenticated_rewrite_tasks(self):
        plays = yaml.safe_load((ROOT / "playbooks/adguard-dns.yml").read_text())
        self.assertEqual(len(plays), 1)
        self.assertEqual(plays[0]["hosts"], "adguard")
        self.assertNotIn("roles", plays[0])
        self.assertEqual(plays[0]["tasks"][0]["ansible.builtin.import_role"],
                         {"name": "adguard", "tasks_from": "dns"})
        tasks = yaml.safe_load((ROOT / "roles/adguard/tasks/dns.yml").read_text())
        modules = {key for task in tasks for key in task
                   if key.startswith("ansible.builtin.")}
        self.assertEqual(modules, {"ansible.builtin.assert", "ansible.builtin.uri",
                                  "ansible.builtin.include_tasks"})
        api_tasks = [task for task in tasks if "ansible.builtin.uri" in task]
        self.assertTrue(api_tasks)
        for task in api_tasks:
            self.assertTrue(task["no_log"])
            self.assertFalse(task["ansible.builtin.uri"]["use_proxy"])
        main = yaml.safe_load((ROOT / "roles/adguard/tasks/main.yml").read_text())
        self.assertIn({"name": "Reconcile managed DNS without changing service data",
                       "ansible.builtin.import_tasks": "dns.yml"}, main)

    def test_autobrr_name_resolves_to_a_source_restricted_https_proxy(self):
        hosts = ROOT / "inventories/homelab/host_vars"
        dns = yaml.safe_load((hosts / "adguard-01.yml").read_text())
        records = [item for item in dns["adguard_dns_rewrites"]
                   if item["domain"] == "autobrr.idios"]
        self.assertEqual(records, [{"domain": "autobrr.idios",
                                    "answer": "192.168.1.3", "enabled": True}])
        proxy = yaml.safe_load((hosts / "proxy-01/main.yml").read_text())
        routes = [item for item in proxy["nginx_vhosts"]
                  if item["server_name"] == "autobrr.idios"]
        self.assertEqual(len(routes), 1)
        route = routes[0]
        self.assertEqual(route["upstream_url"], "http://192.168.1.6:7474")
        self.assertEqual(route["allow_sources"], ["192.168.1.0/24", "100.64.0.0/10"])
        proxy["nginx_vhosts"] = routes
        template = (ROOT / "roles/nginx/templates/reverse-proxy.conf.j2").read_text()
        nginx = Environment(undefined=StrictUndefined).from_string(template).render(proxy)
        self.assertIn("listen 443 ssl;", nginx)
        self.assertIn("deny all;", nginx)
        self.assertIn("proxy_set_header X-Forwarded-Proto https;", nginx)
        media = yaml.safe_load((hosts / "media-01.yml").read_text())
        self.assertTrue(media["media_library_autobrr_enabled"])
        self.assertTrue(media["media_library_autobrr_proxy_enabled"])
        self.assertRegex(media["media_library_autobrr_image"],
                         r"^ghcr.io/autobrr/autobrr:v1\.92\.0@sha256:[a-f0-9]{64}$")

    def test_host_network_ui_allows_only_loopback_and_the_private_proxy(self):
        values = variables()
        guest_role = ROOT / "roles/media_guest"
        values.update(yaml.safe_load((guest_role / "defaults/main.yml").read_text()))
        values.update(media_library_autobrr_enabled=True,
                      media_library_autobrr_proxy_enabled=True,
                      media_service_seerr_ip="172.19.0.2",
                      media_service_seerr_api_ports=[7878, 8989])
        template = (guest_role / "templates/media-proxy-firewall.sh.j2").read_text()
        firewall = Environment(undefined=StrictUndefined).from_string(template).render(values)
        unit = (guest_role / "templates/media-proxy-firewall.service.j2").read_text()
        self.assertIn("Before=docker.service", unit)
        self.assertIn("iptables -I INPUT 1 -j MEDIA-AUTOBRR-INGRESS", firewall)
        local = "iptables -A MEDIA-AUTOBRR-INGRESS -i lo -p tcp --dport 7474 -j ACCEPT"
        proxy = ("iptables -A MEDIA-AUTOBRR-INGRESS -p tcp -s 192.168.1.3/32 "
                 "-d 192.168.1.6/32 --dport 7474 -j ACCEPT")
        deny = "iptables -A MEDIA-AUTOBRR-INGRESS -p tcp --dport 7474 -j DROP"
        self.assertIn(local, firewall)
        self.assertIn(proxy, firewall)
        self.assertLess(firewall.index(local), firewall.index(deny))
        self.assertLess(firewall.index(proxy), firewall.index(deny))
        values["media_library_autobrr_proxy_enabled"] = False
        firewall = Environment(undefined=StrictUndefined).from_string(template).render(values)
        self.assertNotIn(proxy, firewall)
        self.assertIn(deny, firewall)

    def test_private_proxy_changes_only_the_ui_bind_and_trusted_peer(self):
        values = variables()
        self.assertFalse(values["media_library_autobrr_proxy_enabled"])
        config = tomllib.loads(render("autobrr-config.toml.j2", values))
        self.assertEqual(config["host"], "127.0.0.1")
        self.assertEqual(config["trustedProxies"], [])
        values.update(media_library_autobrr_enabled=True,
                      media_library_autobrr_proxy_enabled=True)
        config = tomllib.loads(render("autobrr-config.toml.j2", values))
        self.assertEqual(config["host"], "192.168.1.6")
        self.assertEqual(config["trustedProxies"], ["192.168.1.3"])
        self.assertFalse(config["oidcDisableBuiltInLogin"])
        unit = render("autobrr-admission.service.j2", values)
        self.assertIn("serve", unit)
        self.assertNotIn("192.168.1.6", unit)

    def test_optional_private_authenticated_container_has_no_payload_access(self):
        values = variables()
        values.update(media_service_docker_subnet="172.19.0.0/16")
        self.assertFalse(values["media_library_autobrr_enabled"])
        self.assertNotIn("autobrr",
                         yaml.safe_load(render("compose.yml.j2", values))["services"])
        values["media_library_autobrr_enabled"] = True
        compose = yaml.safe_load(render("compose.yml.j2", values))
        service = compose["services"]["autobrr"]
        self.assertEqual(service["image"], "ghcr.io/autobrr/autobrr:v1.92.0")
        self.assertEqual(service["network_mode"], "host")
        self.assertNotIn("ports", service)
        self.assertEqual(service["user"], "1000:1000")
        self.assertEqual(service["volumes"], ["/srv/media-config/autobrr:/config"])
        self.assertIn("umask 077", service["entrypoint"][-1])
        self.assertTrue(service["read_only"])
        self.assertEqual(service["logging"]["driver"], "none")
        config = tomllib.loads(render("autobrr-config.toml.j2", values))
        self.assertEqual(config["host"], "127.0.0.1")
        self.assertEqual(config["port"], 7474)
        self.assertFalse(config["oidcDisableBuiltInLogin"])
        self.assertFalse(config["checkForUpdates"])
        self.assertEqual(config["logPath"], "/config/logs/autobrr.log")
        admission = json.loads(render("autobrr-admission.json.j2", values))
        self.assertEqual(admission["downloads"], "/srv/media/downloads")
        self.assertEqual(admission["timezone"], "Etc/UTC")
        self.assertNotIn("password", admission)
        policy = json.loads(render("autobrr-filter-policy.json.j2", values))
        self.assertEqual(policy["initial_action"], "Test")
        self.assertEqual(policy["indexer"], "torrentleech")
        self.assertEqual(policy["announce_types"], ["NEW"])
        self.assertTrue(policy["freeleech"])
        self.assertEqual(policy["freeleech_percent"], 100)
        self.assertEqual(policy["maximum_bytes"], 16_000_000_000)
        self.assertEqual(policy["maximum_outstanding_torrents"], 2)
        self.assertEqual(policy["allocation_bytes"], 40_000_000_000)
        self.assertEqual(policy["admission_ceiling_bytes"], 35_000_000_000)
        self.assertEqual(policy["physical_headroom_bytes"], 5_000_000_000)
        self.assertTrue(policy["review_required_before_pilot_reuse"])
        self.assertEqual(policy["maximum_downloads"], 1)
        self.assertEqual(policy["download_period"], "local-calendar-day")
        self.assertEqual(policy["timezone"], "Etc/UTC")
        self.assertEqual(policy["on_error"], "Reject")
        payload = (ROLE / "files/autobrr-webhook.json").read_text()
        self.assertIn(".TorrentHash | toJson", payload)
        self.assertIn(".FreeleechPercent", payload)
        self.assertIn(".Size", payload)

    def test_application_update_cannot_activate_or_initialize_admissions(self):
        tasks = [task for _, task in selected_tasks(ROOT / "playbooks/media-applications.yml")]
        text = yaml.safe_dump(tasks)
        for forbidden in ("--confirm-policy", "--confirm-test-only", "--since",
                          "--outcome", "--confirm-action-disabled"):
            self.assertNotIn(forbidden, text)
        assertions = [task["ansible.builtin.assert"]
                      for task in tasks if "ansible.builtin.assert" in task]
        self.assertTrue(any("autobrr" in str(item) and "@sha256:" in str(item)
                            for item in assertions))
        installs = [task for task in tasks
                    if "autobrr-admission.py" in str(task.get("ansible.builtin.copy", {}))]
        self.assertEqual(len(installs), 1)
        self.assertEqual(installs[0]["ansible.builtin.copy"]["mode"], "0755")
        unit = render("autobrr-admission.service.j2", variables())
        self.assertIn("RuntimeDirectory=media-autobrr", unit)
        self.assertIn("UMask=0077", unit)
        self.assertIn("ProtectSystem=strict", unit)
        self.assertIn("ReadWritePaths=/srv/media-config/autobrr-admission", unit)
        self.assertNotIn(" activate", unit)
        reloads = [task for task in tasks
                   if task.get("community.docker.docker_compose_v2", {}).get("services")
                   == ["autobrr"]]
        self.assertEqual(len(reloads), 1)
        self.assertIn("media_library_autobrr_enabled", reloads[0]["when"])
        self.assertIn("media_library_autobrr_policy.changed",
                      str(reloads[0]["when"]))

    def test_service_backup_quiesces_autobrr_and_serializes_admission_state(self):
        inventory = yaml.safe_load(
            (ROOT / "inventories/homelab/host_vars/media-01.yml").read_text())
        sources = {item["source_path"]: item
                   for item in inventory["backup_source_export_media_sources"]}
        for path in ("/srv/media-config/autobrr", "/srv/media-config/autobrr-admission",
                     "/etc/media-autobrr/admission.json"):
            self.assertIn(path, sources)
        self.assertIn("/etc/media-autobrr/auth.json",
                      inventory["backup_source_export_media_exclusion_reasons"])
        exporter = (ROOT / "roles/backup_source_export/templates/"
                    "homelab-media-backup-export.j2").read_text()
        self.assertIn("flock -x 9", exporter)
        self.assertLess(exporter.index("flock -x 9"),
                        exporter.index('docker compose -f "$library_compose_path" -p "$library_compose_project" stop'))


class AutobrrPolicyEnforcementTest(admission.AdmissionFixture):
    def setUp(self):
        super().setUp()
        self.free_bytes = 100_000_000_000
        self.policy = json.loads(render("autobrr-filter-policy.json.j2", variables()))
        self.ready()

    def test_rendered_pilot_limit_blocks_a_third_torrent(self):
        self.torrents = [
            self.torrent(key=str(index + 2), size=1_000_000_000)
            for index in range(self.policy["maximum_outstanding_torrents"])
        ]
        result = self.run_command("check", self.candidate)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)["reason"], "pilot-torrent-limit")

    def test_rendered_release_maximum_matches_admission_boundary(self):
        maximum = self.policy["maximum_bytes"]
        result = self.run_command("check", {**self.candidate, "size": maximum + 1})
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)["reason"], "release-too-large")
        result = self.run_command("check", {**self.candidate, "size": maximum})
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)["reserved_bytes"], maximum)

    def test_rendered_ceiling_matches_admission_boundary(self):
        size = self.policy["maximum_bytes"] // 2
        with (self.links / "retained").open("wb") as stream:
            stream.truncate(self.policy["admission_ceiling_bytes"] - size)
        result = self.run_command("check", {**self.candidate, "size": size + 1})
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)["reason"], "budget-exhausted")
        result = self.run_command("check", {**self.candidate, "size": size})
        self.assertEqual(result.returncode, 0, result.stdout)
        decision = json.loads(result.stdout)
        self.assertEqual(decision["committed_bytes"] + decision["reserved_bytes"],
                         self.policy["admission_ceiling_bytes"])

    def test_rendered_headroom_matches_admission_boundary(self):
        size = self.policy["maximum_bytes"]
        self.free_bytes = self.policy["physical_headroom_bytes"] + size - 1
        result = self.run_command("check", {**self.candidate, "size": size})
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)["reason"], "physical-headroom")
        self.free_bytes += 1
        result = self.run_command("check", {**self.candidate, "size": size})
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_rendered_category_and_save_path_match_inventory_ownership(self):
        size = self.policy["maximum_bytes"]
        torrent = {**self.torrent(size=size), "category": self.policy["category"],
                   "save_path": self.policy["save_path"]}
        self.torrents = [torrent]
        result = self.run_command("status")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)["committed_bytes"], size)
        self.torrents = [{**torrent, "category": "unrelated-category"}]
        result = self.run_command("status")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)["reason"], "unknown-payload-ownership")


if __name__ == "__main__":
    unittest.main()
