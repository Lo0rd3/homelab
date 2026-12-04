import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


class MonitoringGrafanaAccessTest(unittest.TestCase):
    def test_password_group_matches_grafana_runtime_group(self):
        defaults = (ROOT / "roles/monitoring/defaults/main.yml").read_text()

        self.assertIn('monitoring_grafana_container_gid: "0"', defaults)

    def test_restart_handler_runs_before_monitoring_validation(self):
        tasks = yaml.safe_load((ROOT / "roles/monitoring/tasks/main.yml").read_text())
        validation_index = next(
            i for i, task in enumerate(tasks)
            if task.get("ansible.builtin.include_tasks") == "validate.yml"
        )
        flush_index = next(
            i for i, task in enumerate(tasks)
            if task.get("ansible.builtin.meta") == "flush_handlers"
        )
        self.assertLess(flush_index, validation_index)
        self.assertNotIn("when", tasks[flush_index])
        notifying_tasks = [
            i for i, task in enumerate(tasks)
            if task.get("notify") == "Restart monitoring stack"
        ]
        self.assertTrue(notifying_tasks)
        self.assertTrue(all(i < flush_index for i in notifying_tasks))
        handlers = yaml.safe_load(
            (ROOT / "roles/monitoring/handlers/main.yml").read_text()
        )
        restart = next(h for h in handlers if h["name"] == "Restart monitoring stack")
        self.assertEqual(
            restart["community.docker.docker_compose_v2"]["state"], "restarted"
        )
        self.assertNotIn("async", restart)
        self.assertFalse(restart.get("ignore_errors", False))

    def test_runtime_access_checks_run_before_http_health_checks(self):
        validation = yaml.safe_load(
            (ROOT / "roles/monitoring/tasks/validate.yml").read_text()
        )
        access_index = next(
            i for i, task in enumerate(validation)
            if task["name"] == "Check Grafana runtime access"
        )
        http_indexes = [
            i for i, task in enumerate(validation) if "ansible.builtin.uri" in task
        ]
        self.assertTrue(http_indexes)
        self.assertTrue(all(access_index < i for i in http_indexes))
        access = validation[access_index]
        command = access["ansible.builtin.command"]["argv"]
        self.assertIn("exec", command)
        self.assertIn("grafana", command)
        self.assertEqual(
            command[-1],
            "test -r {{ monitoring_grafana_admin_password_file }} "
            "&& test -r /var/lib/grafana && test -w /var/lib/grafana",
        )
        self.assertFalse(access.get("ignore_errors", False))


if __name__ == "__main__":
    unittest.main()
