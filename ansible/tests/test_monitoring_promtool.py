import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from jinja2 import Environment, FileSystemLoader, StrictUndefined
import yaml


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures/prometheus"
VERSION = (FIXTURES / "version.txt").read_text().strip()


class MonitoringPromtoolPrerequisiteTest(unittest.TestCase):
    def run_promtool_tests(self, **variables):
        return subprocess.run(
            [sys.executable, "-m", "unittest",
             "test_monitoring_promtool.MonitoringPromtoolTest", "-v"],
            cwd=Path(__file__).parent,
            env={**os.environ, **variables},
            capture_output=True, text=True, timeout=30,
        )

    def test_missing_promtool_fails_when_required(self):
        result = self.run_promtool_tests(
            PROMTOOL="/nonexistent/homelab-promtool", REQUIRE_PROMTOOL="1"
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Provision it separately", result.stderr)
        self.assertIn("Offline validation never downloads", result.stderr)

    def test_missing_promtool_reports_an_incomplete_optional_check(self):
        result = self.run_promtool_tests(
            PROMTOOL="/nonexistent/homelab-promtool", REQUIRE_PROMTOOL="0"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("skipped", result.stderr)

    def test_wrong_version_fails_even_when_optional(self):
        with tempfile.TemporaryDirectory(prefix="homelab-promtool-version-") as directory:
            executable = Path(directory) / "promtool"
            executable.write_text(
                f"#!{sys.executable}\nprint('promtool, version 0.0.0')\n"
            )
            executable.chmod(0o700)
            result = self.run_promtool_tests(
                PROMTOOL=str(executable), REQUIRE_PROMTOOL="0"
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(f"Expected promtool {VERSION}", result.stderr)


class MonitoringPromtoolTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.promtool = shutil.which(os.environ.get("PROMTOOL", "promtool"))
        if not cls.promtool:
            message = (
                f"promtool {VERSION} is required. Provision it separately, then set "
                "PROMTOOL to its path. Offline validation never downloads it."
            )
            if os.environ.get("REQUIRE_PROMTOOL") == "1":
                raise RuntimeError(message)
            raise unittest.SkipTest(message)
        result = subprocess.run(
            [cls.promtool, "--version"], capture_output=True, text=True, check=True
        )
        if not re.search(
            rf"\bversion {re.escape(VERSION)}(?:\s|,|$)",
            result.stdout + result.stderr,
        ):
            raise RuntimeError(f"Expected promtool {VERSION}: {result.stdout}{result.stderr}")

    def test_rendered_configuration_rules_and_alert_behavior(self):
        env = Environment(
            loader=FileSystemLoader(ROOT / "roles/monitoring/templates"),
            undefined=StrictUndefined,
        )
        env.filters["to_json"] = json.dumps
        variables = {}
        for path in (
            ROOT / "roles/monitoring/defaults/main.yml",
            ROOT / "inventories/homelab/group_vars/monitoring.yml",
            ROOT / "inventories/homelab/host_vars/monitoring-01.yml",
        ):
            variables.update(yaml.safe_load(path.read_text()))
        self.assertEqual(
            variables["monitoring_prometheus_image_tag"], f"v{VERSION}",
            "Update the promtool pin with the deployed Prometheus version.",
        )

        with tempfile.TemporaryDirectory(prefix="homelab-promtool-") as directory:
            directory = Path(directory)
            rules = directory / "system.rules.yml"
            rules.write_text(env.get_template(
                "prometheus/rules/system.rules.yml.j2"
            ).render(**variables))
            rendered = env.get_template("prometheus/prometheus.yml.j2").render(**variables)
            # Only relocate the container's absolute rule mount. Keep the rest
            # of the rendered configuration unchanged for promtool.
            self.assertIn("/etc/prometheus/rules/*.yml", rendered)
            config = directory / "prometheus.yml"
            config.write_text(rendered.replace("/etc/prometheus/rules/*.yml", str(rules)))
            commands = [
                ["check", "config", str(config)],
                ["check", "rules", str(rules)],
            ]
            for fixture in sorted(FIXTURES.glob("*.yml")):
                target = directory / fixture.name
                target.write_text(fixture.read_text())
                commands.append(["test", "rules", str(target)])
            for command in commands:
                with self.subTest(command=command):
                    result = subprocess.run(
                        [self.promtool, *command], cwd=directory,
                        capture_output=True, text=True, timeout=60,
                    )
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
