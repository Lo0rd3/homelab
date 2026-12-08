"""Offline scope checks for steady-state managed DNS updates."""

from pathlib import Path
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]


class AdguardDnsWorkflowTest(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
