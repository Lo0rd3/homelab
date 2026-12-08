"""Exercise the admission command with a local qBittorrent HTTP fixture."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import unittest
from urllib.parse import parse_qs, urlsplit


ROOT = Path(__file__).resolve().parents[1]
COMMAND = ROOT / "roles/media_library/files/autobrr-admission.py"


class AdmissionFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.downloads = self.root / "downloads"
        self.ratio = self.downloads / "autobrr-ratio"
        self.links = self.downloads / "cross-seeds"
        self.ratio.mkdir(parents=True)
        self.links.mkdir()
        (self.downloads.parent / "movies").mkdir()
        (self.downloads.parent / "tv").mkdir()
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        self.runtime = self.root / "runtime"
        self.runtime.mkdir(mode=0o700)
        self.torrents = []
        self.files = {}
        self.files_available = True
        self.auth_ok = True
        self.login_status = 200
        self.login_cookie = True
        self.free_bytes = None
        self.now = None
        self.inventory_requested = threading.Event()
        self.inventory_versions = []
        self.inventory_resume = threading.Event()
        self.inventory_resume.set()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                self.send_response(owner.login_status if owner.auth_ok else 200)
                if owner.auth_ok and owner.login_cookie:
                    self.send_header("Set-Cookie", "SID=fixture-session; HttpOnly; Path=/")
                self.end_headers()
                if owner.login_status != 204 or not owner.auth_ok:
                    self.wfile.write(b"Ok." if owner.auth_ok else b"Fails.")

            def do_GET(self):
                owner.inventory_requested.set()
                owner.inventory_resume.wait(5)
                query = urlsplit(self.path)
                data = owner.torrents
                status = 200
                if query.path == "/api/v2/torrents/info" and owner.inventory_versions:
                    data = owner.inventory_versions.pop(0)
                if query.path == "/api/v2/torrents/files":
                    key = parse_qs(query.query).get("hash", [""])[0]
                    torrent = next((t for t in owner.torrents if t.get("hash") == key), {})
                    data = owner.files.get(key, [{
                        "index": 0, "name": key + ".payload",
                        "size": torrent.get("total_size"), "priority": 1,
                        "progress": 0 if torrent.get("amount_left") else 1,
                    }])
                    status = 200 if owner.files_available else 503
                self.send_response(status)
                self.end_headers()
                try:
                    self.wfile.write(json.dumps(data).encode())
                except BrokenPipeError:
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        auth = self.root / "auth.json"
        auth.write_text(json.dumps({
            "username": "fixture-user", "password": "do-not-print-this-password",
            "webhook_token": "a" * 64,
        }))
        auth.chmod(0o600)
        self.config = self.root / "config.json"
        self.config.write_text(json.dumps({
            "downloads": str(self.downloads), "state_directory": str(self.state),
            "runtime_directory": str(self.runtime), "auth_file": str(auth),
            "qbittorrent_url": f"http://127.0.0.1:{self.server.server_port}",
            "timezone": "Etc/UTC",
        }))
        self.config.chmod(0o600)
        self.candidate = {
            "hash": "1" * 40, "size": 1_000_000_000,
            "indexer": "torrentleech", "announce_type": "NEW",
            "freeleech": True, "freeleech_percent": 100,
        }

    def run_command(self, command, payload=None, *args):
        executable = [os.sys.executable, str(COMMAND)]
        if self.free_bytes is not None:
            # Inject the operating-system statistic, not admission internals.
            executable = [os.sys.executable, "-c",
                          "import os,runpy,types,sys;"
                          f"os.statvfs=lambda path: types.SimpleNamespace(f_bavail={self.free_bytes},f_frsize=1);"
                          f"sys.argv[0]={str(COMMAND)!r};"
                          f"runpy.run_path({str(COMMAND)!r},run_name='__main__')"]
        if self.now is not None:
            executable = [os.sys.executable, "-c",
                          "import datetime,runpy,sys\n"
                          "class Clock(datetime.datetime):\n"
                          " @classmethod\n"
                          " def now(cls,tz=None):\n"
                          f"  value=cls.fromisoformat({self.now!r})\n"
                          "  return value.astimezone(tz) if tz else value.replace(tzinfo=None)\n"
                          "datetime.datetime=Clock\n"
                          f"sys.argv[0]={str(COMMAND)!r}\n"
                          f"runpy.run_path({str(COMMAND)!r},run_name='__main__')"]
        return subprocess.run(
            [*executable, "--config", str(self.config), command, *args],
            input=json.dumps(payload) if payload is not None else "",
            text=True, capture_output=True,
        )

    def ready(self):
        for command, args in (
            ("init", ()),
            ("observe", ("--since", "2000-01-01T00:00:00+00:00", "--confirm-test-only")),
            ("reconcile", ("--confirm-inventory",)), ("activate", ("--confirm-policy",)),
        ):
            result = self.run_command(command, None, *args)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def torrent(self, key="2", size=24_000_000_000, left=0):
        return {
            "hash": key * 40, "category": "autobrr-ratio",
            "save_path": "/data/downloads/autobrr-ratio",
            "download_path": "/data/downloads/autobrr-ratio/.incomplete",
            "content_path": "/data/downloads/autobrr-ratio/" + key * 40 + ".payload",
            "has_metadata": True,
            "total_size": size, "amount_left": left, "added_on": 946684800,
        }


class AdmissionTest(AdmissionFixture):
    def test_equal_named_copies_stay_charged_at_the_35_gb_boundary(self):
        self.free_bytes = 100_000_000_000
        self.ready()
        self.torrents = [self.torrent(size=16_000_000_000)]
        name = "2" * 40 + ".payload"
        for path in (self.ratio / name, self.links / name):
            with path.open("wb") as stream:
                stream.truncate(16_000_000_000)
        status = json.loads(self.run_command("status").stdout)
        self.assertEqual(status["committed_bytes"], 32_000_000_000)
        result = self.run_command(
            "check", {**self.candidate, "size": 16_000_000_000})
        self.assertEqual(json.loads(result.stdout)["reason"], "budget-exhausted")
        with (self.links / name).open("wb") as stream:
            stream.truncate(3_000_000_000)
        result = self.run_command(
            "check", {**self.candidate, "size": 16_000_000_000})
        self.assertEqual(result.returncode, 0, result.stdout)
        decision = json.loads(result.stdout)
        self.assertEqual(decision["committed_bytes"] + decision["reserved_bytes"],
                         35_000_000_000)

    def test_incomplete_suffix_files_keep_their_charge_until_proven_complete(self):
        self.free_bytes = 100_000_000_000
        self.ready()
        self.torrents = [self.torrent(size=16_000_000_000, left=8_000_000_000)]
        name = "2" * 40 + ".payload"
        self.torrents[0]["content_path"] = "/data/downloads/autobrr-ratio/.incomplete/" + name
        incomplete = self.ratio / ".incomplete"
        incomplete.mkdir()
        path = incomplete / (name + ".!qB")
        with path.open("wb") as stream:
            stream.truncate(8_000_000_000)
        result = self.run_command(
            "check", {**self.candidate, "size": 16_000_000_000})
        self.assertEqual(json.loads(result.stdout)["reason"], "budget-exhausted")
        path.rename(self.ratio / name)
        with (self.ratio / name).open("wb") as stream:
            stream.truncate(16_000_000_000)
        self.torrents = [self.torrent(size=16_000_000_000)]
        result = self.run_command(
            "check", {**self.candidate, "size": 16_000_000_000})
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_padding_keeps_the_full_client_reservation(self):
        self.free_bytes = 100_000_000_000
        self.ready()
        self.torrents = [self.torrent(size=16_000_000_000)]
        name = "2" * 40 + ".payload"
        self.files["2" * 40] = [{
            "index": 0, "name": name, "size": 15_000_000_000,
            "priority": 1, "progress": 1,
        }]
        with (self.ratio / name).open("wb") as stream:
            stream.truncate(15_000_000_000)
        result = self.run_command(
            "check", {**self.candidate, "size": 16_000_000_000})
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)["committed_bytes"], 16_000_000_000)

    def test_invalid_or_unavailable_file_metadata_never_frees_budget(self):
        self.free_bytes = 100_000_000_000
        self.ready()
        self.torrents = [self.torrent(size=16_000_000_000)]
        name = "2" * 40 + ".payload"
        entry = {"index": 0, "name": name, "size": 16_000_000_000,
                 "priority": 1, "progress": 1}
        with (self.ratio / name).open("wb") as stream:
            stream.truncate(16_000_000_000)
        for files in (
            [], [entry, entry], [{**entry, "name": "../escaped"}],
            [{**entry, "name": "/absolute"}], [{**entry, "name": "a\\b"}],
            [{**entry, "size": 16_000_000_001}], [{**entry, "priority": "1"}],
            [{**entry, "progress": float("nan")}],
            [{**entry, "progress": True}],
        ):
            self.files["2" * 40] = files
            result = self.run_command(
                "check", {**self.candidate, "size": 16_000_000_000})
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertNotIn("do-not-print-this-password", result.stdout + result.stderr)
        self.files.clear()
        self.files_available = False
        self.assertNotEqual(self.run_command("check", self.candidate).returncode, 0)
        self.files_available = True
        self.torrents[0]["download_path"] = "/data/downloads/incomplete"
        self.assertNotEqual(self.run_command("check", self.candidate).returncode, 0)

    def test_inventory_changes_during_overlap_accounting_reject(self):
        self.free_bytes = 100_000_000_000
        self.ready()
        self.torrents = [self.torrent(size=16_000_000_000)]
        with (self.ratio / ("2" * 40 + ".payload")).open("wb") as stream:
            stream.truncate(16_000_000_000)
        self.inventory_versions = [self.torrents, []]
        result = self.run_command(
            "check", {**self.candidate, "size": 16_000_000_000})
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["reason"], "client-inventory-changed")
        self.assertNotIn("1" * 40,
                         json.loads(self.run_command("status").stdout)["records"])

    def test_completed_file_length_mismatch_rejects_without_reserving(self):
        self.free_bytes = 100_000_000_000
        self.ready()
        self.torrents = [self.torrent(size=16_000_000_000)]
        with (self.ratio / ("2" * 40 + ".payload")).open("wb") as stream:
            stream.truncate(15_000_000_000)
        result = self.run_command(
            "check", {**self.candidate, "size": 16_000_000_000})
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["reason"], "invalid-payload-size")

    def test_qbittorrent_53_login_requires_a_session_cookie_with_http_204(self):
        self.login_status = 204
        self.ready()
        self.login_cookie = False
        result = self.run_command("check", self.candidate)
        self.assertNotEqual(result.returncode, 0)
        self.login_cookie = True
        result = self.run_command("check", self.candidate)
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_active_payload_and_its_retained_hardlinks_are_not_double_counted(self):
        self.free_bytes = 100_000_000_000
        self.ready()
        self.torrents = [self.torrent(size=16_000_000_000)]
        payload = self.ratio / ("2" * 40 + ".payload")
        with payload.open("wb") as stream:
            stream.truncate(16_000_000_000)
        os.link(payload, self.links / "first-retained")
        os.link(payload, self.downloads.parent / "movies" / "imported")
        result = self.run_command(
            "check", {**self.candidate, "size": 16_000_000_000})
        self.assertEqual(result.returncode, 0, result.stdout)
        decision = json.loads(result.stdout)
        self.assertEqual(decision["committed_bytes"], 16_000_000_000)
        self.assertEqual(decision["reserved_bytes"], 16_000_000_000)
        self.torrents.append(self.torrent(key="1", size=16_000_000_000))
        with (self.ratio / ("1" * 40 + ".payload")).open("wb") as stream:
            stream.truncate(16_000_000_000)
        status = json.loads(self.run_command("status").stdout)
        self.assertEqual(status["committed_bytes"], 32_000_000_000)

    def test_two_torrent_pilot_counts_all_states_and_retains_missing_history(self):
        self.free_bytes = 100_000_000_000
        self.ready()
        self.torrents = [self.torrent(size=16_000_000_000)]
        result = self.run_command(
            "check", {**self.candidate, "size": 16_000_000_000})
        self.assertEqual(result.returncode, 0, result.stdout)
        self.now = "2040-01-01T12:00:00+00:00"
        for state in ("downloading", "stoppedDL", "pausedDL", "stoppedUP", "uploading"):
            self.torrents = [
                {**self.torrent(key=key, size=16_000_000_000), "state": state}
                for key in ("1", "2")
            ]
            result = self.run_command("check", {**self.candidate, "hash": "3" * 40})
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn(json.loads(result.stdout)["reason"],
                          ("pilot-torrent-limit", "daily-limit"))
        self.torrents = []
        self.now = "2040-01-02T12:00:00+00:00"
        result = self.run_command("check", {**self.candidate, "hash": "3" * 40})
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)["reason"], "pilot-torrent-limit")
        records = json.loads(self.run_command("status").stdout)["records"]
        self.assertEqual(set(records), {"1" * 40, "2" * 40})

    def test_pilot_accepts_exactly_16_decimal_gb_and_rejects_one_byte_above(self):
        self.free_bytes = 21_000_000_000
        self.ready()
        oversized = self.run_command(
            "check", {**self.candidate, "size": 16_000_000_001})
        self.assertNotEqual(oversized.returncode, 0)
        self.assertEqual(json.loads(oversized.stdout)["reason"], "release-too-large")
        admitted = self.run_command(
            "check", {**self.candidate, "size": 16_000_000_000})
        self.assertEqual(admitted.returncode, 0, admitted.stdout)
        self.assertEqual(json.loads(admitted.stdout)["reserved_bytes"], 16_000_000_000)

    def test_initialization_and_observation_cannot_authorize_downloads(self):
        result = self.run_command("init")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotEqual(self.run_command("check", self.candidate).returncode, 0)
        self.assertEqual(self.run_command("observe").returncode, 0)
        self.assertEqual(self.run_command("reconcile", None, "--confirm-inventory").returncode, 0)
        result = self.run_command("activate", None, "--confirm-policy")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("observation", result.stdout)
        self.assertNotIn("do-not-print-this-password", result.stdout + result.stderr)

    def test_exact_decimal_budget_and_size_boundary_and_duplicate_rejection(self):
        self.ready()
        with (self.links / "retained").open("wb") as stream:
            stream.truncate(34_000_000_000)
        admitted = self.run_command("check", self.candidate)
        self.assertEqual(admitted.returncode, 0, admitted.stdout)
        self.assertEqual(json.loads(admitted.stdout)["result"], "admit")
        repeated = self.run_command("check", self.candidate)
        self.assertNotEqual(repeated.returncode, 0)
        self.assertIn("duplicate-candidate", repeated.stdout)
        status = json.loads(self.run_command("status").stdout)
        self.assertEqual(status["committed_bytes"], 35_000_000_000)
        self.assertEqual(status["remaining_bytes"], 1_000_000_000)

    def test_unknown_partial_freeleech_other_tracker_and_oversize_reject(self):
        self.ready()
        for field, value in (
            ("freeleech", False), ("freeleech_percent", 50),
            ("freeleech_percent", None), ("freeleech_percent", True),
            ("indexer", "other"), ("announce_type", "PROMO"),
            ("size", 0), ("size", None), ("size", 16_000_000_001),
            ("size", True), ("hash", ""),
        ):
            with self.subTest(field=field, value=value):
                result = self.run_command("check", {**self.candidate, field: value})
                self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(self.run_command("status").stdout)["records"], {})

    def test_incomplete_paused_commitment_and_one_byte_over_budget_reject(self):
        self.ready()
        self.torrents = [{**self.torrent(size=34_000_000_001, left=200_000_000),
                          "state": "stoppedDL"}]
        result = self.run_command("check", self.candidate)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("budget-exhausted", result.stdout)

    def test_successful_addition_reconciles_and_occupies_daily_slot(self):
        self.ready()
        self.assertEqual(self.run_command("check", self.candidate).returncode, 0)
        self.torrents = [self.torrent(key="1", size=1_000_000_000)]
        result = self.run_command("check", {**self.candidate, "hash": "3" * 40})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("daily-limit", result.stdout)
        self.torrents = []
        status = json.loads(self.run_command("status").stdout)
        self.assertEqual(status["records"]["1" * 40]["status"], "added")
        self.assertEqual(status["committed_bytes"], 1_000_000_000)

    def test_retained_hardlinks_survive_original_and_client_removal(self):
        self.ready()
        payload = self.ratio / "payload"
        with payload.open("wb") as stream:
            stream.truncate(34_000_000_001)
        os.link(payload, self.links / "retained")
        payload.unlink()
        result = self.run_command("check", self.candidate)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("budget-exhausted", result.stdout)
        self.assertEqual(
            json.loads(self.run_command("status").stdout)["committed_bytes"],
            34_000_000_001,
        )

    def test_external_hardlink_and_symlink_ownership_are_unknown(self):
        self.ready()
        payload = self.ratio / "payload"
        payload.write_bytes(b"payload")
        os.link(payload, self.root / "unknown")
        result = self.run_command("check", self.candidate)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown-hardlink-ownership", result.stdout)
        (self.root / "unknown").unlink()
        (self.links / "unsafe").symlink_to(payload)
        self.assertNotEqual(self.run_command("check", self.candidate).returncode, 0)

    def test_known_library_hardlinks_do_not_break_existing_import_behavior(self):
        self.ready()
        source = self.downloads / "library-download"
        source.write_bytes(b"payload")
        os.link(source, self.links / "retained")
        os.link(source, self.downloads.parent / "movies" / "imported")
        result = self.run_command("check", self.candidate)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)["committed_bytes"], 7)

    def test_exact_physical_headroom_reserves_incomplete_bytes(self):
        self.ready()
        self.torrents = [self.torrent(size=2_000_000_000, left=2_000_000_000)]
        self.free_bytes = 7_999_999_999
        result = self.run_command("check", self.candidate)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("physical-headroom", result.stdout)
        self.free_bytes = 8_000_000_000
        self.assertEqual(self.run_command("check", self.candidate).returncode, 0)

    def test_concurrent_candidates_cannot_share_a_reservation(self):
        self.ready()
        processes = []
        for key in ("1", "3"):
            process = subprocess.Popen(
                [os.sys.executable, str(COMMAND), "--config", str(self.config), "check"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True,
            )
            process.stdin.write(json.dumps({**self.candidate, "hash": key * 40}))
            process.stdin.close()
            process.stdin = None
            processes.append(process)
        results = [process.communicate(timeout=10) for process in processes]
        self.assertEqual(sorted(p.returncode for p in processes), [0, 1], results)
        self.assertEqual(json.loads(self.run_command("status").stdout)["committed_bytes"],
                         1_000_000_000)

    def test_pending_reservation_survives_interruption_and_reconciliation(self):
        self.ready()
        self.assertEqual(self.run_command("check", self.candidate).returncode, 0)
        self.inventory_requested.clear()
        self.inventory_resume.clear()
        process = subprocess.Popen(
            [os.sys.executable, str(COMMAND), "--config", str(self.config), "check"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        process.stdin.write(json.dumps({**self.candidate, "hash": "3" * 40}))
        process.stdin.close()
        process.stdin = None
        try:
            self.assertTrue(self.inventory_requested.wait(3))
            process.kill()
            process.communicate(timeout=5)
        finally:
            self.inventory_resume.set()
            if process.poll() is None:
                process.kill()
                process.communicate()
        self.assertEqual(self.run_command("reconcile", None, "--confirm-inventory").returncode, 0)
        result = self.run_command("activate", None, "--confirm-policy")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unresolved-addition", result.stdout)
        self.assertEqual(json.loads(self.run_command("status").stdout)["remaining_bytes"],
                         1_000_000_000)

    def test_failed_or_abandoned_action_needs_explicit_disabled_attestation(self):
        self.ready()
        self.assertEqual(self.run_command("check", self.candidate).returncode, 0)
        arguments = ("--hash", "1" * 40, "--outcome", "failed",
                     "--confirm-action-disabled")
        self.assertNotEqual(self.run_command("resolve", None, *arguments).returncode, 0)
        self.assertEqual(self.run_command("disable").returncode, 0)
        self.assertEqual(self.run_command("resolve", None, *arguments).returncode, 0)
        status = json.loads(self.run_command("status").stdout)
        self.assertEqual(status["committed_bytes"], 0)
        self.assertEqual(self.run_command("reconcile", None, "--confirm-inventory").returncode, 0)
        self.assertEqual(self.run_command("activate", None, "--confirm-policy").returncode, 0)
        self.assertNotEqual(self.run_command("check", self.candidate).returncode, 0)
        self.assertEqual(self.run_command(
            "check", {**self.candidate, "hash": "3" * 40}).returncode, 0)

    def test_restore_cannot_reuse_runtime_approval_or_duplicate_a_grab(self):
        self.ready()
        original = {p.name: p.read_bytes() for p in self.state.iterdir()}
        self.assertEqual(self.run_command("check", self.candidate).returncode, 0)
        # Restore the previous Service backup through the public filesystem boundary.
        for name, content in original.items():
            (self.state / name).write_bytes(content)
        result = self.run_command("check", self.candidate)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("reconciliation-required", result.stdout)
        self.torrents = [self.torrent(key="1", size=1_000_000_000)]
        self.assertEqual(self.run_command("reconcile", None, "--confirm-inventory").returncode, 0)
        result = self.run_command("check", self.candidate)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.run_command("activate", None, "--confirm-policy").returncode, 0)
        self.assertNotEqual(self.run_command("check", self.candidate).returncode, 0)

    def test_client_errors_invalid_sizes_configuration_state_and_filesystem_reject(self):
        self.ready()
        self.auth_ok = False
        result = self.run_command("check", self.candidate)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("do-not-print-this-password", result.stdout + result.stderr)
        self.auth_ok = True
        self.torrents = [self.torrent(size=0)]
        self.assertNotEqual(self.run_command("check", self.candidate).returncode, 0)
        self.torrents = [self.torrent()]
        del self.torrents[0]["amount_left"]
        self.assertNotEqual(self.run_command("check", self.candidate).returncode, 0)
        self.torrents = [{**self.torrent(), "category": "tv",
                          "save_path": "/data/downloads/autobrr-ratio/nested"}]
        self.assertNotEqual(self.run_command("check", self.candidate).returncode, 0)
        self.torrents = []
        self.ratio.rmdir()
        self.assertNotEqual(self.run_command("check", self.candidate).returncode, 0)
        self.ratio.mkdir()
        self.config.write_text('{"password": "do-not-print-this-password"}')
        result = self.run_command("check", self.candidate)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("do-not-print-this-password", result.stdout + result.stderr)

    def test_corrupt_or_missing_state_never_reinitializes_implicitly(self):
        self.ready()
        # Corrupt files without depending on the command's storage schema.
        for path in self.state.glob("*.json"):
            path.write_text("invalid-state-do-not-print")
        result = self.run_command("check", self.candidate)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("invalid-state-do-not-print", result.stdout + result.stderr)
        for path in self.state.glob("*.json"):
            path.unlink()
        self.assertNotEqual(self.run_command("check", self.candidate).returncode, 0)

    def test_webhook_accepts_chunked_autobrr_payload_and_requires_authentication(self):
        self.ready()
        process = subprocess.Popen(
            [os.sys.executable, str(COMMAND), "--config", str(self.config),
             "serve", "--port", "0"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            line = process.stdout.readline()
            self.assertTrue(line, process.stderr.read() if process.poll() is not None else "")
            port = json.loads(line)["port"]
            connection = HTTPConnection("127.0.0.1", port, timeout=3)
            self.addCleanup(connection.close)
            connection.request("POST", "/check", body=json.dumps(self.candidate),
                               headers={"X-Admission-Token": "invalid"})
            response = connection.getresponse()
            self.assertEqual(response.status, 403)
            response.read()
            connection.request(
                "POST", "/check",
                body=iter([json.dumps(self.candidate).encode()]),
                headers={"X-Admission-Token": "a" * 64}, encode_chunked=True,
            )
            response = connection.getresponse()
            self.assertEqual(response.status, 200, response.read())
            response.read()
            self.assertEqual(json.loads(self.run_command("status").stdout)["remaining_bytes"],
                             1_000_000_000)
        finally:
            process.terminate()
            _, stderr = process.communicate(timeout=5)
        self.assertNotIn("do-not-print-this-password", stderr)

    def test_restore_inventory_history_is_durable_and_missing_history_can_be_recovered(self):
        self.ready()
        self.torrents = [self.torrent(key="4", size=1_000_000_000)]
        self.assertNotEqual(self.run_command("reconcile").returncode, 0)
        self.assertEqual(self.run_command(
            "reconcile", None, "--confirm-inventory").returncode, 0)
        self.torrents = []
        status = json.loads(self.run_command("status").stdout)
        self.assertEqual(status["committed_bytes"], 1_000_000_000)
        result = self.run_command(
            "recover", None, "--hash", "5" * 40, "--size", "1000000000",
            "--confirm-history",
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        status = json.loads(self.run_command("status").stdout)
        self.assertEqual(status["committed_bytes"], 2_000_000_000)

    def test_calendar_day_limit_and_no_expiry_for_unknown_addition(self):
        self.now = "2026-12-08T23:59:59+00:00"
        self.ready()
        self.assertEqual(self.run_command("check", self.candidate).returncode, 0)
        self.now = "2040-01-01T12:00:00+00:00"
        result = self.run_command("check", {**self.candidate, "hash": "3" * 40})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unresolved-addition", result.stdout)
        self.now = "2026-12-08T23:59:59+00:00"
        self.torrents = [self.torrent(key="1", size=1_000_000_000)]
        result = self.run_command("check", {**self.candidate, "hash": "3" * 40})
        self.assertIn("daily-limit", result.stdout)
        self.now = "2026-12-09T00:00:00+00:00"
        self.assertEqual(self.run_command(
            "check", {**self.candidate, "hash": "3" * 40}).returncode, 0)

    def test_exact_48_hour_observation_boundary(self):
        self.now = "2026-12-08T00:00:00+00:00"
        self.assertEqual(self.run_command("init").returncode, 0)
        self.assertEqual(self.run_command("observe").returncode, 0)
        self.assertEqual(self.run_command(
            "reconcile", None, "--confirm-inventory").returncode, 0)
        self.now = "2026-12-09T23:59:59+00:00"
        self.assertNotEqual(self.run_command(
            "activate", None, "--confirm-policy").returncode, 0)
        self.now = "2026-12-10T00:00:00+00:00"
        self.assertEqual(self.run_command(
            "activate", None, "--confirm-policy").returncode, 0)

    def test_duplicate_configuration_keys_reject_without_reserving(self):
        self.ready()
        text = self.config.read_text()
        self.config.write_text(text[:-1] + ', "timezone": "Etc/UTC"}')
        result = self.run_command("check", self.candidate)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.config.write_text(text)
        self.assertEqual(json.loads(self.run_command("status").stdout)["records"], {})

    def test_unavailable_client_and_insecure_credentials_reject_without_secrets(self):
        self.ready()
        auth = self.root / "auth.json"
        auth.chmod(0o666)
        result = self.run_command("check", self.candidate)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("do-not-print-this-password", result.stdout + result.stderr)
        auth.chmod(0o600)
        self.server.shutdown()
        self.server.server_close()
        result = self.run_command("check", self.candidate)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("do-not-print-this-password", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
