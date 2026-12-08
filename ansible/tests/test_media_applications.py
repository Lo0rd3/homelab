"""Offline contract checks for the operator-facing application entrypoint."""

import os
import subprocess
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


def load(path):
    return yaml.safe_load(path.read_text())


def selected_tasks(playbook):
    """Expand static imports without executing any Ansible task."""
    selected = []

    def expand(tasks, role=None):
        for task in tasks:
            if any(key in task for key in ("ansible.builtin.include_role",
                                          "ansible.builtin.include_tasks",
                                          "include_role", "include_tasks")):
                raise AssertionError("Application scope must use static imports")
            if any(key in task for key in ("block", "rescue", "always")):
                raise AssertionError("Expand task blocks before checking application scope")
            if "ansible.builtin.import_role" in task:
                spec = task["ansible.builtin.import_role"]
                expand(load(ROOT / "roles" / spec["name"] / "tasks" /
                            (spec.get("tasks_from", "main") + ".yml")), spec["name"])
            elif "ansible.builtin.import_tasks" in task:
                expand(load(ROOT / "roles" / role / "tasks" /
                            task["ansible.builtin.import_tasks"]), role)
            else:
                selected.append((role, task))

    for play in load(playbook):
        if play.get("roles"):
            raise AssertionError("Application entrypoint must select explicit task files")
        for section in ("pre_tasks", "tasks", "post_tasks"):
            expand(play.get(section, []))
    return selected


class MediaApplicationsTest(unittest.TestCase):
    def test_application_entrypoint_excludes_guest_and_platform_maintenance(self):
        path = ROOT / "playbooks/media-applications.yml"
        plays = load(path)
        self.assertEqual(len(plays), 1)
        self.assertEqual(plays[0]["hosts"], "media")
        tasks = selected_tasks(path)
        self.assertEqual({role for role, _ in tasks} - {None},
                         {"media_guest", "media_library"})
        text = yaml.safe_dump([task for _, task in tasks])
        for forbidden in ("ansible.builtin.apt", "ansible.builtin.reboot",
                          "GRUB", "retention", "backup", "baseline",
                          "node_exporter", "cadvisor"):
            self.assertNotIn(forbidden, text)
        self.assertIn("Install Media Service reverse proxy firewall rules", text)
        self.assertIn("Install Media Service administrative port restriction", text)

    def test_both_compose_projects_validate_before_updates_and_health_follows(self):
        tasks = [task for _, task in selected_tasks(
            ROOT / "playbooks/media-applications.yml")]
        updates = [i for i, task in enumerate(tasks)
                   if "community.docker.docker_compose_v2" in task]
        configs = [i for i, task in enumerate(tasks)
                   if "config" in task.get("ansible.builtin.command", {}).get("argv", [])]
        self.assertEqual(len(updates), 4)
        self.assertEqual(len(configs), 2)
        self.assertLess(max(configs), min(updates))
        flushes = [i for i, task in enumerate(tasks)
                   if task.get("ansible.builtin.meta") == "flush_handlers"]
        self.assertTrue(any(max(configs) < i < min(updates) for i in flushes))
        for i in updates:
            self.assertTrue(tasks[i]["community.docker.docker_compose_v2"]["wait"])
        health = [i for i, task in enumerate(tasks)
                  if "ansible.builtin.uri" in task]
        self.assertEqual(len(health), 2)
        self.assertLess(max(updates), min(health))
        urls = [tasks[i]["ansible.builtin.uri"]["url"] for i in health]
        self.assertTrue(any("/health" in url for url in urls))
        self.assertTrue(any("/api/v1/settings/public" in url for url in urls))
        for i in health:
            self.assertFalse(tasks[i]["ansible.builtin.uri"]["use_proxy"])

    def test_ansible_lists_only_the_tested_application_task_graph(self):
        path = ROOT / "playbooks/media-applications.yml"
        result = subprocess.run(
            ["ansible-playbook", str(path), "--list-tasks", "--limit", "media-01"],
            cwd=ROOT,
            env={**os.environ, "ANSIBLE_CONFIG": str(ROOT / "ansible.cfg")},
            capture_output=True,
            text=True,
            check=True,
        )
        listed = [line.split("\tTAGS:")[0].strip()
                  for line in result.stdout.splitlines()
                  if "\tTAGS:" in line and not line.lstrip().startswith("play #")]
        expected = [f"{role} : {task['name']}" if role else task["name"]
                    for role, task in selected_tasks(path)]
        self.assertEqual(listed, expected)


if __name__ == "__main__":
    unittest.main()
