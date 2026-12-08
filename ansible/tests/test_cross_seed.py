"""Offline checks for cross-seed policy, credentials, and client integration."""

import json
import os
from pathlib import Path
import stat
import tempfile
import types
import unittest
from urllib.parse import urlparse

from jinja2 import Environment, StrictUndefined
import yaml


ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/media_library"


def variables():
    values = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    values.update(yaml.safe_load(
        (ROOT / "inventories/homelab/host_vars/media-01.yml").read_text()
    ))
    return values


def render(name, values=None):
    return Environment(undefined=StrictUndefined).from_string(
        (ROLE / "templates" / name).read_text()
    ).render(values or variables())


def setup_module():
    module = types.ModuleType("cross_seed_setup_test")
    exec(compile(render("cross-seed-setup.py.j2"), "cross-seed-setup", "exec"),
         module.__dict__)
    return module


class CrossSeedTest(unittest.TestCase):
    def setUp(self):
        self.setup = setup_module()
        self.indexers = [
            {"id": 1, "enable": True, "privacy": "public", "protocol": "torrent",
             "supportsSearch": True},
            {"id": 2, "enable": True, "privacy": "private", "protocol": "torrent",
             "supportsSearch": True},
        ]
        self.keys = {"PROWLARR_API_KEY": "test-key", "SONARR_API_KEY": "test-sonarr",
                     "RADARR_API_KEY": "test-radarr"}
        self.auth = {"username": "name@host", "password": "special:/?#%&' password"}

    def test_explicit_private_indexer_selection_and_encoded_credentials(self):
        result = self.setup.build_runtime(
            self.indexers, [2, 2], self.keys, self.auth, "a" * 64
        )
        self.assertEqual(result["torznab"],
                         ["http://prowlarr:9696/2/api?apikey=test-key"])
        client = urlparse(result["torrentClients"][0].removeprefix("qbittorrent:"))
        self.assertEqual(client.hostname, "qbittorrent")
        self.assertEqual(client.username, "name%40host")
        self.assertNotIn(self.auth["password"], result["torrentClients"][0])
        self.assertIn("%2F%3F%23%25%26%27%20", client.password)

    def test_public_disabled_missing_and_unsearchable_indexers_are_rejected(self):
        for selected in ([1], [3], []):
            with self.subTest(selected=selected), self.assertRaises(ValueError):
                self.setup.build_runtime(self.indexers, selected, self.keys,
                                         self.auth, "a" * 64)
        for field, value in (("enable", False), ("supportsSearch", False),
                             ("protocol", "usenet")):
            self.indexers[1][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.setup.build_runtime(self.indexers, [2], self.keys,
                                         self.auth, "a" * 64)
            self.indexers[1][field] = True if field != "protocol" else "torrent"

    def test_atomic_secret_files_have_restricted_modes_and_reject_symlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "runtime.json"
            self.setup.atomic_write(path, '{"test": true}', os.getuid(), os.getgid(), 0o640)
            self.assertEqual(json.loads(path.read_text()), {"test": True})
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
            link = Path(directory) / "symlink"
            link.symlink_to(path)
            with self.assertRaises(ValueError):
                self.setup.atomic_write(link, "do-not-write", os.getuid(), os.getgid(), 0o600)
            self.assertEqual(json.loads(path.read_text()), {"test": True})

    def test_completion_hook_is_verified_and_does_not_replace_an_existing_hook(self):
        current = {"autorun_program": "", "autorun_enabled": False}
        writes = []

        def request(path, values=None):
            if values is not None:
                writes.append(path)
                current.update(json.loads(values["json"]))
            return dict(current)

        self.setup.configure_hook(request)
        self.assertEqual(writes, ["/app/setPreferences"])
        self.assertTrue(current["autorun_enabled"])
        self.assertIn('--data-urlencode "infoHash=%I"', current["autorun_program"])
        self.assertNotIn("apikey=", current["autorun_program"])
        current["autorun_program"] = "/config/existing-hook"
        with self.assertRaises(ValueError):
            self.setup.configure_hook(request)
        self.assertEqual(len(writes), 1)

    def test_compose_uses_matching_download_paths_without_publishing_a_port(self):
        compose = yaml.safe_load(render("compose.yml.j2"))
        service = compose["services"]["cross-seed"]
        self.assertEqual(service["image"], "ghcr.io/cross-seed/cross-seed:6.13.9")
        self.assertEqual(service["user"], "1000:1000")
        self.assertEqual(service["command"], "daemon")
        self.assertNotIn("ports", service)
        self.assertNotIn("network_mode", service)
        self.assertNotIn("privileged", service)
        mount = "/srv/media/downloads:/data/downloads"
        self.assertIn(mount, service["volumes"])
        self.assertIn(mount, compose["services"]["qbittorrent"]["volumes"])
        self.assertIn("/etc/media/cross-seed-runtime.json:/run/secrets/cross-seed.json:ro",
                      service["volumes"])
        self.assertFalse(any("sonarr:/config" in mount for mount in service["volumes"]))
        self.assertEqual(service["cap_drop"], ["ALL"])
        values = variables()
        values["media_library_cross_seed_enabled"] = False
        self.assertNotIn("cross-seed", yaml.safe_load(render("compose.yml.j2", values))["services"])

    def test_policy_requires_full_files_and_a_recheck_before_seeding(self):
        policy = render("cross-seed-config.js.j2")
        for setting in (
            'matchMode: "strict"', "skipRecheck: false", "autoResumeMaxDownload: 0",
            "ignoreNonRelevantFilesToResume: false", 'linkType: "hardlink"',
            "flatLinking: false", 'linkCategory: "cross-seed-link"',
            'linkDirs: ["/data/downloads/cross-seeds"]', 'action: "inject"',
            'rssCadence: "30 minutes"', 'searchCadence: "1 day"',
            "delay: 60", "searchLimit: 100", "seasonFromEpisodes: null",
            'require("/run/secrets/cross-seed.json")',
        ):
            self.assertIn(setting, policy)
        for forbidden in ("test-key", "username:", "password:", "TorrentLeech", "KrazyZone"):
            self.assertNotIn(forbidden, policy)


if __name__ == "__main__":
    unittest.main()
