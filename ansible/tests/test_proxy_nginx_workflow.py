import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


class ProxyNginxWorkflowTest(unittest.TestCase):
    def test_focused_entrypoint_selects_only_nginx_for_proxy_hosts(self):
        plays = yaml.safe_load(
            (ROOT / "playbooks/proxy-nginx.yml").read_text()
        )

        self.assertEqual(len(plays), 1)
        play = plays[0]
        self.assertEqual(play["hosts"], "proxy")
        self.assertIs(play["become"], True)
        self.assertEqual(play["roles"], [{"role": "nginx"}])
        self.assertLessEqual(
            set(play), {"name", "hosts", "become", "roles"}
        )

    def test_selected_role_cannot_import_unrelated_tasks_or_dependencies(self):
        role = ROOT / "roles/nginx"
        metadata = role / "meta/main.yml"
        if metadata.exists():
            self.assertFalse(yaml.safe_load(metadata.read_text()).get("dependencies"))

        # Fail closed on new execution mechanisms, including role/task imports.
        allowed_actions = {
            "ansible.builtin.assert",
            "ansible.builtin.stat",
            "ansible.builtin.file",
            "ansible.builtin.apt",
            "ansible.builtin.template",
            "ansible.builtin.command",
            "ansible.builtin.service",
        }
        task_keywords = {
            "name", "loop", "loop_control", "register", "changed_when", "notify",
        }
        for section in ("tasks", "handlers"):
            tasks = yaml.safe_load((role / section / "main.yml").read_text())
            for task in tasks:
                with self.subTest(section=section, task=task["name"]):
                    actions = set(task) - task_keywords
                    self.assertEqual(len(actions), 1)
                    self.assertLessEqual(actions, allowed_actions)
                    if "ansible.builtin.command" in task:
                        self.assertEqual(task["ansible.builtin.command"], "nginx -t")
                    if "ansible.builtin.apt" in task:
                        self.assertEqual(task["ansible.builtin.apt"]["name"], "nginx")
                        self.assertEqual(task["ansible.builtin.apt"]["state"], "present")
                    if "ansible.builtin.service" in task:
                        self.assertEqual(
                            task["ansible.builtin.service"]["name"], "nginx"
                        )

    def test_nginx_keeps_external_secret_checks_and_validates_before_reload(self):
        role = ROOT / "roles/nginx"
        tasks = yaml.safe_load((role / "tasks/main.yml").read_text())
        commands = [task.get("ansible.builtin.command") for task in tasks]
        render_index = next(
            i for i, task in enumerate(tasks) if "ansible.builtin.template" in task
        )
        self.assertEqual(commands.count("nginx -t"), 1)
        self.assertGreater(commands.index("nginx -t"), render_index)
        self.assertEqual(tasks[render_index]["notify"], "Reload Nginx")
        # Existing TLS and authentication prerequisites must not be bypassed.
        checked_paths = {
            task["ansible.builtin.stat"]["path"]
            for task in tasks if "ansible.builtin.stat" in task
        }
        self.assertLessEqual(
            {
                "{{ nginx_tls_certificate_path }}",
                "{{ nginx_tls_private_key_path }}",
                "{{ item.tls_certificate_path }}",
                "{{ item.tls_private_key_path }}",
                "{{ item.auth_basic_user_file }}",
            },
            checked_paths,
        )
        handlers = yaml.safe_load((role / "handlers/main.yml").read_text())
        self.assertEqual(
            handlers,
            [{
                "name": "Reload Nginx",
                "ansible.builtin.service": {"name": "nginx", "state": "reloaded"},
            }],
        )


if __name__ == "__main__":
    unittest.main()
