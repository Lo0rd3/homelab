import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]


class OfflineValidationTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="homelab-offline-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.root = self.directory / "repo"
        self.root.mkdir()
        command = ROOT / "validate-offline.py"
        if command.exists():
            shutil.copy(command, self.root / command.name)
        self.bin = self.directory / "bin"
        self.bin.mkdir()
        self.log = self.directory / "commands.jsonl"
        self.environment = {
            **os.environ,
            "PATH": str(self.bin),
            "HOMELAB_PYTHON": str(self.bin / "controller"),
            "PROMTOOL": str(self.bin / "promtool"),
        }
        self.write("ansible/requirements-controller.txt",
                   "ansible-core==2.21.5\nJinja2==3.1.6\nPyYAML==6.0.3\n")
        self.write("ansible/requirements.yml",
                   "collections:\n  - name: ansible.posix\n    version: 1.6.2\n")
        self.write("ansible/.ansible/collections/ansible_collections/ansible/posix/MANIFEST.json",
                   json.dumps({"collection_info": {"namespace": "ansible",
                                                  "name": "posix", "version": "1.6.2"}}))
        self.write("ansible/tests/fixtures/prometheus/version.txt", "3.3.0\n")
        self.write("ansible/playbooks/proxy.yml", "---\n")
        self.write("ansible/playbooks/site.yml", "---\n")
        self.write("ansible/ansible.cfg", "[defaults]\n")
        self.write("terraform/environments/homelab/.terraform/modules/modules.json",
                   '{"Modules": [{"Key": "vms", "Dir": "../../modules/vm"}]}\n')
        (self.root / "terraform/modules/vm").mkdir(parents=True)
        self.executable("controller", """
if sys.argv[1] == "-c" and len(sys.argv) > 3:
    print(json.dumps({"python": [3, 14], "packages": {
        "ansible-core": "2.21.5", "Jinja2": "3.1.6", "PyYAML": "6.0.3"}}))
elif sys.argv[1] == "-c":
    print(json.dumps([{"name": "ansible.posix", "version": "1.6.2"}]))
""")
        self.executable("terraform")
        self.executable("promtool", "print('promtool, version 3.3.0')\n")

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def executable(self, name, body=""):
        path = self.bin / name
        path.write_text(
            f"#!{sys.executable}\nimport json, os, sys\n"
            f"with open({str(self.log)!r}, 'a') as log:\n"
            "    log.write(json.dumps({'tool': os.path.basename(sys.argv[0]), "
            "'args': sys.argv[1:], 'cwd': os.getcwd(), 'env': dict(os.environ)}) + '\\n')\n"
            + body
        )
        path.chmod(0o700)

    def run_command(self):
        return subprocess.run(
            [sys.executable, str(self.root / "validate-offline.py")],
            cwd=self.directory, env=self.environment,
            capture_output=True, text=True, timeout=30,
        )

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_runs_all_checks_from_outside_root_without_live_or_download_commands(self):
        result = self.run_command()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.calls()
        self.assertEqual(
            [(call["tool"], call["args"]) for call in calls if call["args"][0] != "-c"],
            [
                ("promtool", ["--version"]),
                ("terraform", ["fmt", "-check", "-recursive"]),
                ("terraform", ["validate", "-no-color"]),
                ("controller", ["-m", "ansible.cli.inventory", "--graph"]),
                ("controller", ["-m", "ansible.cli.playbook",
                                "playbooks/proxy.yml", "--syntax-check"]),
                ("controller", ["-m", "ansible.cli.playbook",
                                "playbooks/site.yml", "--syntax-check"]),
                ("controller", ["-m", "unittest", "discover", "-s", "tests", "-v"]),
            ],
        )
        self.assertIn("Offline validation passed", result.stdout)
        self.assertEqual(calls[-1]["cwd"], str(self.root / "ansible"))
        self.assertEqual(calls[-1]["env"]["REQUIRE_PROMTOOL"], "1")

    def test_missing_playbooks_does_not_report_complete_validation(self):
        for path in (self.root / "ansible/playbooks").glob("*.yml"):
            path.unlink()
        result = self.run_command()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No playbooks", result.stderr)
        self.assertNotIn("Offline validation passed", result.stdout)

    def assert_prerequisite_failure(self, result, message):
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stderr)
        self.assertIn("platform-operations.md", result.stderr)
        self.assertNotIn("Offline validation passed", result.stdout)
        if self.log.exists():
            self.assertFalse(any(
                call["args"][0] in ("fmt", "validate", "-m")
                for call in self.calls()
            ))

    def test_missing_controller_has_environment_selection_guidance(self):
        self.environment["HOMELAB_PYTHON"] = str(self.bin / "missing")
        self.assert_prerequisite_failure(self.run_command(), "Set HOMELAB_PYTHON")

    def test_selected_virtual_environment_interpreter_path_is_preserved(self):
        target = self.bin / "installed-python"
        (self.bin / "controller").rename(target)
        (self.bin / "controller").symlink_to(target)
        result = self.run_command()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.calls()[-1]["tool"], "controller")

    def test_wrong_python_minor_fails_before_validation(self):
        self.executable("controller", "print(json.dumps({'python': [3, 13]}))\n")
        self.assert_prerequisite_failure(self.run_command(), "Controller Python must be 3.14")

    def test_missing_python_dependency_has_shared_requirements_guidance(self):
        self.executable("controller", """
print(json.dumps({"python": [3, 14], "packages": {
    "ansible-core": "2.21.5", "Jinja2": None, "PyYAML": "6.0.3"}}))
""")
        self.assert_prerequisite_failure(self.run_command(), "Jinja2==3.1.6")

    def test_wrong_controller_version_fails_before_validation(self):
        self.executable("controller", """
print(json.dumps({"python": [3, 14], "packages": {"ansible-core": "2.19.0"}}))
""")
        self.assert_prerequisite_failure(self.run_command(), "ansible-core==2.21.5")

    def test_missing_terraform_has_preparation_guidance(self):
        (self.bin / "terraform").unlink()
        self.assert_prerequisite_failure(self.run_command(), "Missing Terraform")

    def test_missing_promtool_cannot_be_downgraded_to_optional(self):
        self.environment.update(PROMTOOL=str(self.bin / "missing"), REQUIRE_PROMTOOL="0")
        self.assert_prerequisite_failure(self.run_command(), "Missing promtool")

    def test_wrong_promtool_version_fails_before_validation(self):
        self.executable("promtool", "print('promtool, version 3.3.1')\n")
        self.assert_prerequisite_failure(self.run_command(), "Expected promtool 3.3.0")

    def test_missing_collection_has_offline_install_guidance(self):
        manifest = self.root / (
            "ansible/.ansible/collections/ansible_collections/ansible/posix/MANIFEST.json"
        )
        manifest.unlink()
        self.assert_prerequisite_failure(self.run_command(), "collection ansible.posix 1.6.2")

    def test_wrong_collection_version_has_offline_install_guidance(self):
        self.write("ansible/.ansible/collections/ansible_collections/ansible/posix/MANIFEST.json",
                   '{"collection_info": {"namespace": "ansible", "name": "posix", "version": "2.0.0"}}')
        self.assert_prerequisite_failure(self.run_command(), "collection ansible.posix 1.6.2")

    def test_inventory_filter_dependency_is_explicitly_pinned(self):
        requirements = yaml.safe_load((ROOT / "ansible/requirements.yml").read_text())
        pins = {item["name"]: item["version"] for item in requirements["collections"]}
        self.assertEqual(pins.get("community.library_inventory_filtering_v1"), "1.1.5")

    def test_inventory_filter_dependency_requires_the_pinned_manifest(self):
        self.executable("controller", """
if len(sys.argv) > 3:
    print(json.dumps({"python": [3, 14], "packages": {
        "ansible-core": "2.21.5", "Jinja2": "3.1.6", "PyYAML": "6.0.3"}}))
else:
    print(json.dumps([{"name": "community.library_inventory_filtering_v1", "version": "1.1.5"}]))
""")
        for version in (None, "1.1.4", "1.1.5"):
            with self.subTest(version=version):
                if version:
                    self.write(
                        "ansible/.ansible/collections/ansible_collections/community/"
                        "library_inventory_filtering_v1/MANIFEST.json",
                        json.dumps({"collection_info": {
                            "namespace": "community",
                            "name": "library_inventory_filtering_v1", "version": version,
                        }}),
                    )
                result = self.run_command()
                if version == "1.1.5":
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                else:
                    self.assert_prerequisite_failure(
                        result, "collection community.library_inventory_filtering_v1 1.1.5",
                    )

    def test_missing_module_initialization_never_runs_init(self):
        (self.root / "terraform/environments/homelab/.terraform/modules/modules.json").unlink()
        self.assert_prerequisite_failure(self.run_command(), "never runs terraform init")

    def test_stale_module_directory_blocks_validation(self):
        (self.root / "terraform/modules/vm").rmdir()
        self.assert_prerequisite_failure(self.run_command(), "local modules are not initialized")

    def test_failed_check_stops_remaining_checks_and_reports_incomplete(self):
        self.executable("terraform", "sys.exit(1)\n")
        result = self.run_command()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Offline validation incomplete", result.stderr)
        self.assertNotIn("Offline validation passed", result.stdout)
        self.assertEqual(self.calls()[-1]["args"], ["fmt", "-check", "-recursive"])

    def test_ambient_credentials_and_command_overrides_do_not_reach_checks(self):
        self.environment.update({
            "TF_VAR_api_token": "fixture",
            "TF_CLI_ARGS": "-invalid",
            "TF_CLI_CONFIG_FILE": "/fixture/credentials",
            "ANSIBLE_VAULT_PASSWORD_FILE": "/fixture/credentials",
            "ANSIBLE_CONFIG": "/fixture/ansible.cfg",
            "PYTHONPATH": "/fixture/python",
            "AWS_ACCESS_KEY_ID": "fixture",
            "REQUIRE_PROMTOOL": "0",
        })
        self.write(".env", "exit 97\n")
        result = self.run_command()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for call in self.calls():
            environment = call["env"]
            for name in ("TF_VAR_api_token", "TF_CLI_ARGS", "ANSIBLE_VAULT_PASSWORD_FILE",
                         "PYTHONPATH", "AWS_ACCESS_KEY_ID"):
                self.assertNotIn(name, environment)
            self.assertEqual(environment["ANSIBLE_CONFIG"], str(self.root / "ansible/ansible.cfg"))
            self.assertEqual(environment["CHECKPOINT_DISABLE"], "1")
            self.assertEqual(environment["REQUIRE_PROMTOOL"], "1")
            self.assertNotEqual(environment["HOME"], os.environ.get("HOME"))


if __name__ == "__main__":
    unittest.main()
