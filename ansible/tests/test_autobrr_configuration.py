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
        self.assertEqual(policy["maximum_bytes"], 1_000_000_000)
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
        self.policy = json.loads(render("autobrr-filter-policy.json.j2", variables()))
        self.ready()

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
        self.torrents = [self.torrent(
            size=self.policy["admission_ceiling_bytes"] - size)]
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
        remaining = size * 2
        self.torrents = [self.torrent(size=remaining, left=remaining)]
        self.free_bytes = self.policy["physical_headroom_bytes"] + remaining + size - 1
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
