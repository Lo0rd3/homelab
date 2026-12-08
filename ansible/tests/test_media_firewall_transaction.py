"""Run rendered firewall scripts against local packet-filter command fixtures."""

from ipaddress import ip_address, ip_network
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import test_media_guest as guest

ROOT = guest.ROOT


def verdict(state, source, destination="192.168.1.6", port=7474, interface="eth0"):
    """Evaluate the fixture's INPUT rules independently of script command order."""
    def visit(chain):
        for rule in state["chains"][chain]:
            matches = True
            for flag, value in (("-s", source), ("-d", destination)):
                if flag in rule:
                    matches &= ip_address(value) in ip_network(rule[rule.index(flag) + 1])
            for flag, value in (("-i", interface), ("-p", "tcp"),
                                ("--dport", str(port))):
                if flag in rule:
                    matches &= rule[rule.index(flag) + 1] == value
            if not matches:
                continue
            target = rule[rule.index("-j") + 1]
            if target in ("ACCEPT", "DROP", "RETURN"):
                return target
            result = visit(target)
            if result != "RETURN":
                return result
        return "RETURN"
    result = visit("INPUT")
    return state["policies"]["INPUT"] if result == "RETURN" else result


class MediaFirewallTransactionTest(unittest.TestCase):
    def initial_state(self, installed=True):
        state = {
            "policies": {"INPUT": "ACCEPT", "FORWARD": "DROP", "OUTPUT": "ACCEPT"},
            "chains": {
                "INPUT": [["-p", "tcp", "--dport", "22", "-j", "ACCEPT"]],
                "FORWARD": [["-j", "DOCKER-USER"]],
                "OUTPUT": [],
                "DOCKER-USER": [["-j", "OPERATOR-POLICY"]],
                "OPERATOR-POLICY": [["-s", "203.0.113.1/32", "-j", "DROP"]],
            },
        }
        if installed:
            state["chains"]["INPUT"].insert(0, ["-j", "MEDIA-AUTOBRR-INGRESS"])
            state["chains"]["MEDIA-AUTOBRR-INGRESS"] = [
                ["-i", "lo", "-p", "tcp", "--dport", "7474", "-j", "ACCEPT"],
                ["-p", "tcp", "-s", "192.168.1.3/32", "-d", "192.168.1.6/32",
                 "--dport", "7474", "-j", "ACCEPT"],
                ["-p", "tcp", "--dport", "7474", "-j", "DROP"],
                ["-j", "RETURN"],
            ]
        return state

    def run_firewall(self, initial, failure="", proxy=True):
        script = guest.MediaGuestTest().render_firewall()
        if not proxy:
            # Render the supported SSH-only configuration, not a modified script.
            import yaml
            from jinja2 import Environment, StrictUndefined
            values = yaml.safe_load(
                (ROOT / "roles/media_guest/defaults/main.yml").read_text())
            values.update(yaml.safe_load(
                (ROOT / "inventories/homelab/host_vars/media-01.yml").read_text()))
            values["media_library_autobrr_proxy_enabled"] = False
            script = Environment(undefined=StrictUndefined).from_string(
                (ROOT / "roles/media_guest/templates/media-proxy-firewall.sh.j2")
                .read_text()).render(values)
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            fixture = ROOT / "tests/fixtures/firewall_cli.py"
            for command in ("iptables", "iptables-restore"):
                (directory / command).write_text(
                    f"#!/bin/sh\nFIREWALL_COMMAND={command} "
                    f"exec /usr/bin/python3 '{fixture}' \"$@\"\n")
                (directory / command).chmod(0o755)
            state = directory / "state.json"
            trace = directory / "trace.jsonl"
            state.write_text(json.dumps(initial))
            result = subprocess.run(
                ["/bin/sh"], input=script, text=True, capture_output=True,
                env={**os.environ, "PATH": str(directory),
                     "FIREWALL_STATE": str(state), "FIREWALL_TRACE": str(trace),
                     "FIREWALL_FAIL": failure})
            snapshots = [json.loads(line) for line in trace.read_text().splitlines()]
            return result, json.loads(state.read_text()), snapshots

    def assert_restricted(self, snapshots):
        for index, state in enumerate(snapshots):
            with self.subTest(step=index):
                for source in ("192.168.1.96", "192.168.1.4", "100.64.0.2",
                               "203.0.113.5"):
                    self.assertEqual(verdict(state, source), "DROP")
                self.assertEqual(verdict(state, "127.0.0.1", interface="lo"), "ACCEPT")
                self.assertEqual(verdict(state, "192.168.1.4", port=22), "ACCEPT")

    def test_installed_ui_restriction_remains_effective_through_every_update_step(self):
        initial = self.initial_state()
        result, final, snapshots = self.run_firewall(initial)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_restricted(snapshots)
        for state in snapshots:
            self.assertEqual(verdict(state, "192.168.1.3"), "ACCEPT")
            self.assertEqual(verdict(state, "192.168.1.3", destination="192.168.1.7"),
                             "DROP")
        self.assertEqual(final["policies"], initial["policies"])
        for chain in ("INPUT", "FORWARD", "OUTPUT", "OPERATOR-POLICY"):
            self.assertEqual(final["chains"][chain], initial["chains"][chain])
        self.assertIn(["-j", "OPERATOR-POLICY"], final["chains"]["DOCKER-USER"])

    def test_failed_rule_preparation_or_commit_preserves_the_installed_firewall(self):
        for failure in ("deny", "commit"):
            with self.subTest(failure=failure):
                initial = self.initial_state()
                result, final, snapshots = self.run_firewall(initial, failure=failure)
                self.assertNotEqual(result.returncode, 0)
                self.assert_restricted(snapshots)
                self.assertEqual(final, initial)

    def test_first_install_links_only_a_complete_restriction(self):
        initial = self.initial_state(installed=False)
        result, final, snapshots = self.run_firewall(initial)
        self.assertEqual(result.returncode, 0, result.stderr)
        reachable = [state for state in snapshots
                     if ["-j", "MEDIA-AUTOBRR-INGRESS"] in state["chains"]["INPUT"]]
        self.assertTrue(reachable)
        self.assert_restricted(reachable)
        self.assertEqual(verdict(final, "192.168.1.3"), "ACCEPT")
        for failure in ("deny", "commit"):
            result, final, _ = self.run_firewall(initial, failure=failure)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(final, initial)

    def test_ssh_only_update_removes_proxy_access_without_opening_other_sources(self):
        result, final, snapshots = self.run_firewall(self.initial_state(), proxy=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_restricted(snapshots)
        self.assertEqual(verdict(final, "192.168.1.3"), "DROP")
        self.assertEqual(verdict(final, "127.0.0.1", interface="lo"), "ACCEPT")
