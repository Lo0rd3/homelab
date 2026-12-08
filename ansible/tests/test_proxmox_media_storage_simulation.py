"""Run the real role task sequence with controller-only fake disk operations."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/proxmox_media_storage"
FIXTURE = ROOT / "tests/fixtures/storage_simulation"
DEVICE = "/dev/disk/by-id/usb-SanDisk_SIMULATED"


class StorageSimulationTest(unittest.TestCase):
    def simulate(self, overrides=None, variables=None, previous=None):
        state = previous or {
            "trace": [],
            "missing": [],
            "unsupported": [],
            "partition": False,
            "filesystem": False,
            "registered": False,
            "block_device": True,
            "device_type": "disk",
            "root_disk": False,
        }
        state.update(overrides or {})
        state["trace"] = []
        tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
        # Fail closed. No task can fall through to a real disk or host module.
        simulated = {
            "ansible.builtin.command": "command",
            "ansible.builtin.stat": "stat",
            "ansible.builtin.file": "file",
            "ansible.builtin.wait_for": "wait_for",
            "ansible.posix.mount": "mount",
        }
        for task in tasks:
            modules = [key for key in task if key.startswith("ansible.")]
            self.assertEqual(len(modules), 1)
            module = modules[0]
            if module in simulated:
                task["fake"] = dict(task.pop(module), kind=simulated[module])
            else:
                self.assertIn(module, ("ansible.builtin.assert", "ansible.builtin.set_fact"))
        defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
        defaults.update(
            proxmox_media_storage_device=DEVICE,
            proxmox_media_storage_confirm_device=DEVICE,
        )
        defaults.update(variables or {})
        with tempfile.TemporaryDirectory(prefix="storage-simulation-") as directory:
            directory = Path(directory)
            state_path = directory / "state.json"
            state_path.write_text(json.dumps(state))
            playbook = directory / "simulation.yml"
            playbook.write_text(yaml.safe_dump([{
                "hosts": "localhost",
                "gather_facts": False,
                "connection": "local",
                "vars": defaults,
                "tasks": tasks,
            }]))
            environment = {
                "PATH": os.defpath,
                "HOME": str(directory),
                "ANSIBLE_CONFIG": str(directory / "ansible.cfg"),
                "ANSIBLE_ACTION_PLUGINS": str(FIXTURE / "plugins/action"),
                "ANSIBLE_LOCAL_TEMP": str(directory / "ansible-tmp"),
                "ANSIBLE_NOCOLOR": "1",
                "STORAGE_SIMULATION_STATE": str(state_path),
            }
            (directory / "ansible.cfg").write_text("[defaults]\nretry_files_enabled=False\n")
            completed = subprocess.run(
                [sys.executable, "-m", "ansible.cli.playbook",
                 "-i", "localhost,", str(playbook)],
                env=environment, cwd=directory, text=True, capture_output=True, timeout=30,
            )
            return completed, json.loads(state_path.read_text())

    def destructive_commands(self, state):
        return [
            args["argv"][0]
            for kind, args in state["trace"]
            if kind == "command" and args["argv"][0] in ("wipefs", "parted", "mkfs.ext4")
            and "--help" not in args["argv"] and "-V" not in args["argv"]
        ]

    def test_unsupported_blkid_stops_before_disk_changes(self):
        completed, state = self.simulate({"unsupported": ["blkid"]})
        self.assertNotEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(self.destructive_commands(state), [], completed.stdout)
        self.assertIn("Unsupported behavior", completed.stdout)

    def test_missing_utilities_stop_before_disk_changes(self):
        for utility in (
            "readlink", "lsblk", "findmnt", "wipefs", "parted",
            "partprobe", "mkfs.ext4", "blkid", "pvesm", "grep",
        ):
            with self.subTest(utility=utility):
                completed, state = self.simulate({"missing": [utility]})
                self.assertNotEqual(completed.returncode, 0, completed.stdout + completed.stderr)
                self.assertIn("Missing fake utility", completed.stdout)
                self.assertEqual(self.destructive_commands(state), [])

    def test_unsupported_utility_probes_stop_before_disk_changes(self):
        for utility in ("wipefs", "parted", "partprobe", "mkfs.ext4", "pvesm", "grep"):
            with self.subTest(utility=utility):
                completed, state = self.simulate({"unsupported": [utility]})
                self.assertNotEqual(completed.returncode, 0, completed.stdout + completed.stderr)
                self.assertIn("Unsupported behavior", completed.stdout)
                self.assertEqual(self.destructive_commands(state), [])

    def test_blkid_help_without_required_option_stops_before_disk_changes(self):
        completed, state = self.simulate({"help_output": "unsupported legacy options"})
        self.assertNotEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn("Media storage requires blkid with --match-tag support", completed.stdout)
        self.assertEqual(self.destructive_commands(state), [])

    def test_invalid_identity_and_confirmation_stop_before_disk_changes(self):
        cases = [
            {"proxmox_media_storage_device": "/dev/sdz"},
            {"proxmox_media_storage_device": "/dev/disk/by-id/usb-Other_SIMULATED"},
            {"proxmox_media_storage_device": DEVICE + "-part1"},
            {"proxmox_media_storage_confirm_device": DEVICE + "_WRONG"},
        ]
        for variables in cases:
            with self.subTest(variables=variables):
                completed, state = self.simulate(variables=variables)
                self.assertNotEqual(completed.returncode, 0, completed.stdout + completed.stderr)
                self.assertIn("exact destructive-operation confirmation", completed.stdout)
                self.assertEqual(state["trace"], [])

    def test_non_block_device_partition_and_root_disk_stop_before_disk_changes(self):
        cases = [
            ({"block_device": False}, "is not a block device"),
            ({"device_type": "part"}, "must identify a whole disk"),
            ({"device_type": "lvm"}, "must identify a whole disk"),
            ({"root_disk": True}, "backs the Proxmox root filesystem"),
        ]
        for overrides, message in cases:
            with self.subTest(overrides=overrides):
                completed, state = self.simulate(overrides)
                self.assertNotEqual(completed.returncode, 0, completed.stdout + completed.stderr)
                self.assertIn(message, completed.stdout)
                self.assertEqual(self.destructive_commands(state), [])

    def test_valid_preparation_then_rerun_preserves_filesystem_and_registration(self):
        completed, state = self.simulate()
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(self.destructive_commands(state), ["wipefs", "parted", "mkfs.ext4"])
        commands = [args["argv"] for kind, args in state["trace"] if kind == "command"]
        expected_tail = [
            ["wipefs", "--all", "/dev/fake-media"],
            ["parted", "--script", "/dev/fake-media",
             "mklabel", "gpt", "mkpart", "primary", "ext4", "0%", "100%"],
            ["partprobe", "/dev/fake-media"],
            ["mkfs.ext4", "-F", "-L", "media", DEVICE + "-part1"],
            ["blkid", "--output", "value", "--match-tag", "UUID", DEVICE + "-part1"],
            ["pvesm", "status", "--storage", "media"],
            ["pvesm", "add", "dir", "media", "--path", "/mnt/pve/media",
             "--content", "images"],
            ["grep", "-A4", "^dir: media$", "/etc/pve/storage.cfg"],
            ["pvesm", "status", "--storage", "media"],
        ]
        self.assertEqual(commands[-len(expected_tail):], expected_tail)
        first_erase = next(
            index for index, (kind, args) in enumerate(state["trace"])
            if kind == "command" and args["argv"] == ["wipefs", "--all", "/dev/fake-media"]
        )
        self.assertEqual(
            [kind for kind, _ in state["trace"][first_erase:]],
            ["command", "command", "command", "wait_for", "command", "command",
             "file", "mount", "command", "command", "command", "command"],
        )
        self.assertTrue(state["filesystem"])
        self.assertTrue(state["registered"])
        self.assertEqual(state["mount"]["src"], "UUID=fake-media-uuid")
        original_mount = state["mount"].copy()

        completed, state = self.simulate(previous=state)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertEqual(self.destructive_commands(state), [])
        self.assertTrue(state["filesystem"])
        self.assertTrue(state["registered"])
        self.assertEqual(state["mount"], original_mount)
        commands = [args["argv"] for kind, args in state["trace"] if kind == "command"]
        self.assertFalse(any(argv[:2] == ["pvesm", "add"] for argv in commands))
        self.assertFalse(any(argv[0] == "partprobe" and "--help" not in argv for argv in commands))
        self.assertEqual(commands[-1], ["pvesm", "status", "--storage", "media"])


if __name__ == "__main__":
    unittest.main()
