import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class MonitoringGrafanaAccessTest(unittest.TestCase):
    def test_password_group_matches_grafana_runtime_group(self):
        defaults = (ROOT / "roles/monitoring/defaults/main.yml").read_text()

        self.assertIn('monitoring_grafana_container_gid: "0"', defaults)

    def test_restart_handler_runs_before_monitoring_validation(self):
        tasks = (ROOT / "roles/monitoring/tasks/main.yml").read_text()

        self.assertLess(
            tasks.index("ansible.builtin.meta: flush_handlers"),
            tasks.index("name: Run monitoring validation checks"),
        )

    def test_runtime_access_checks_run_before_http_health_checks(self):
        validation = (ROOT / "roles/monitoring/tasks/validate.yml").read_text()

        self.assertLess(
            validation.index("name: Check Grafana runtime access"),
            validation.index("name: Verify monitoring HTTP endpoints"),
        )
        self.assertIn("monitoring_grafana_admin_password_file", validation)
        self.assertIn("/var/lib/grafana", validation)


if __name__ == "__main__":
    unittest.main()
