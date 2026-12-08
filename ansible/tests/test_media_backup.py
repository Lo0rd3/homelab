import io
import json
import os
import sqlite3
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

from jinja2 import Environment, StrictUndefined
import yaml

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent


class MediaBackupTest(unittest.TestCase):
    def test_backup_installation_keeps_shared_executable_directory_traversable(self):
        role = ROOT / "roles/backup_source_export"
        values = yaml.safe_load((role / "defaults/main.yml").read_text())
        tasks = yaml.safe_load((role / "tasks/main.yml").read_text())
        environment = Environment(undefined=StrictUndefined)
        environment.filters["dirname"] = lambda value: str(Path(value).parent)
        modes = {}
        for task in tasks:
            action = task.get("ansible.builtin.file", {})
            if action.get("state") != "directory" or "loop" not in task:
                continue
            for item in task["loop"]:
                if isinstance(item, dict):
                    item = {key: environment.from_string(value).render(values)
                            for key, value in item.items()}
                else:
                    item = environment.from_string(item).render(values)
                context = {**values, "item": item}
                path = environment.from_string(action["path"]).render(context)
                mode = environment.from_string(action["mode"]).render(context)
                modes[path] = int(mode, 8)
        self.assertTrue(modes["/usr/local/libexec"] & 0o001,
                        "Non-root applications must traverse the shared executable directory")
        self.assertEqual(modes["/var/lib/homelab-backup/exports"], 0o700)

    def test_inventory_wires_media_into_collection_and_monitoring(self):
        inventory = (ROOT / "inventories/homelab/hosts.yml").read_text()
        backup_vars = (
            ROOT / "inventories/homelab/host_vars/backup-01.yml"
        ).read_text()
        monitoring_vars = (
            ROOT / "inventories/homelab/group_vars/monitoring.yml"
        ).read_text()

        export_group = inventory.split("backup_source_export_hosts:", 1)[1]
        export_group = export_group.split("proxmox_hosts:", 1)[0]
        self.assertIn("media-01: {}", export_group)
        self.assertIn("- name: media-01", backup_vars)
        self.assertIn("repository_prefix: homelab/media-01", backup_vars)
        backup_monitoring = monitoring_vars.split(
            "monitoring_backup_targets:", 1
        )[1]
        self.assertIn("- name: media-01", backup_monitoring)

    def test_media_contract_declares_each_category_and_excludes_replaceable_data(self):
        media_vars = (
            ROOT / "inventories/homelab/host_vars/media-01.yml"
        ).read_text()

        self.assertIn("category: configuration", media_vars)
        self.assertIn("category: database", media_vars)
        self.assertIn("category: request-history", media_vars)
        excluded = media_vars.split(
            "backup_source_export_media_excluded_paths:", 1
        )[1].split("backup_source_export_media_sources:", 1)[0]
        self.assertIn("- /etc/media/secrets.env", excluded)
        self.assertIn("- /srv/media", excluded)
        self.assertIn("- /var/lib/media/jellyfin/cache", excluded)
        sources = media_vars.split("backup_source_export_media_sources:", 1)[1]
        self.assertIn("source_path: /var/lib/media/jellyfin/config", sources)
        self.assertIn("source_path: /var/lib/media/seerr/config", sources)
        for service in ("sonarr", "radarr", "prowlarr", "bazarr", "qbittorrent", "cross-seed"):
            self.assertIn(f"source_path: /srv/media-config/{service}", sources)
        self.assertIn("source_path: /opt/compose/media-library/compose.yml", sources)
        self.assertNotIn("source_path: /srv/media\n", sources)
        self.assertNotIn("source_path: /etc/media/secrets.env", sources)

    def test_media_backup_declares_configuration_and_database_for_every_app(self):
        media_vars = (
            ROOT / "inventories/homelab/host_vars/media-01.yml"
        ).read_text()

        for service in (
            "sonarr", "radarr", "prowlarr", "bazarr", "qbittorrent", "cross-seed"
        ):
            self.assertIn(f"source_path: /srv/media-config/{service}", media_vars)
            self.assertRegex(
                media_vars.split(f"source_path: /srv/media-config/{service}", 1)[1],
                r"category: database",
            )

        self.assertIn("media-library/compose.yml", media_vars)
        self.assertIn("backup_source_export_media_library_compose_path:", media_vars)

    def test_media_runbook_uses_guest_for_vm_and_service_terms(self):
        runbook = (REPO_ROOT / "docs/runbooks/media-01.md").read_text()

        # Docker containers are distinct from the VM or LXC called a Guest.
        runbook = runbook.replace("Docker containers", "").replace("Docker container", "")
        self.assertNotRegex(runbook, r"\bcontainers?\b")

    def test_exporter_streams_declared_data_but_not_secrets_or_media(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            compose = root / "compose"
            settings = root / "settings"
            databases = root / "databases"
            history = root / "request-history"
            application = root / "application"
            media = root / "media"
            export_root = root / "exports"
            command_log = root / "commands.log"
            fake_bin = root / "bin"
            for path in (compose, settings, databases, history, application, media, export_root):
                path.mkdir()
            fake_bin.mkdir()
            for command_name in ("docker", "curl"):
                command = fake_bin / command_name
                command.write_text(
                    "#!/bin/sh\n"
                    f"printf '%s %s\\n' '{command_name}' \"$*\""
                    f" >> '{command_log}'\n"
                )
                command.chmod(0o700)
            (compose / "compose.yml").write_text("services: {}\n")
            (settings / "preferences.yml").write_text("theme: dark\n")
            secret = settings / "secrets.env"
            secret.write_text("TOKEN=do-not-back-up\n")
            (history / "requests.json").write_text('{"requests": []}\n')
            (application / "settings.json").write_text('{"enabled": true}\n')
            (application / "history.json").write_text('{"events": []}\n')
            (media / "movie.mkv").write_text("replaceable media")
            database = databases / "requests.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE request (name TEXT)")
                connection.execute("INSERT INTO request VALUES ('example')")

            variables = {
                "backup_source_export_export_root": str(export_root),
                "backup_source_export_target_name": "media-01",
                "backup_source_export_media_compose_path": str(
                    compose / "compose.yml"
                ),
                "backup_source_export_media_compose_project_name": "media",
                "backup_source_export_media_library_compose_path": str(
                    compose / "library-compose.yml"
                ),
                "backup_source_export_media_library_compose_project_name": "media-library",
                "backup_source_export_media_health_urls": [
                    "http://192.0.2.1:8096/health",
                    "http://192.0.2.1:5055/api/v1/settings/public",
                ],
                "backup_source_export_media_sources": [
                    {
                        "source_path": str(compose),
                        "relative_path": "configuration/compose",
                        "category": "configuration",
                        "mode": "directory",
                        "required": True,
                        "exclude_paths": [],
                    },
                    {
                        "source_path": str(settings),
                        "relative_path": "configuration/settings",
                        "category": "configuration",
                        "mode": "directory",
                        "required": True,
                        "exclude_paths": [str(secret)],
                    },
                    {
                        "source_path": str(databases),
                        "relative_path": "databases",
                        "category": "database",
                        "mode": "sqlite_directory",
                        "required": True,
                        "exclude_paths": [],
                    },
                    {
                        "source_path": str(application),
                        "relative_path": "application/state",
                        "category": "database",
                        "mode": "directory",
                        "required": True,
                        "exclude_paths": [],
                    },
                    {
                        "source_path": str(history),
                        "relative_path": "request-history",
                        "category": "request-history",
                        "mode": "directory",
                        "required": True,
                        "exclude_paths": [],
                    },
                ],
            }
            command = root / "exporter"
            playbook = root / "render.json"
            playbook.write_text(
                json.dumps(
                    [
                        {
                            "name": "Render exporter",
                            "hosts": "localhost",
                            "gather_facts": False,
                            "vars": variables,
                            "tasks": [
                                {
                                    "name": "Render",
                                    "ansible.builtin.template": {
                                        "src": str(
                                            ROOT
                                            / "roles/backup_source_export/templates"
                                            / "homelab-media-backup-export.j2"
                                        ),
                                        "dest": str(command),
                                        "mode": "0700",
                                    },
                                }
                            ],
                        }
                    ]
                )
            )
            subprocess.run(
                [
                    "ansible-playbook",
                    "-i",
                    "localhost,",
                    "-c",
                    "local",
                    str(playbook),
                ],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

            process = subprocess.Popen(
                [str(command)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env={
                    **os.environ,
                    "PATH": f"{fake_bin}:{os.environ['PATH']}",
                },
            )
            result_stdout, result_stderr = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, result_stderr)
            with tarfile.open(fileobj=io.BytesIO(result_stdout)) as archive:
                members = {
                    member.name.removeprefix("./")
                    for member in archive.getmembers()
                }
                self.assertIn("configuration/compose/compose.yml", members)
                self.assertIn("configuration/settings/preferences.yml", members)
                self.assertIn("databases/requests.sqlite3", members)
                self.assertIn("request-history/requests.json", members)
                self.assertIn("application/state/settings.json", members)
                self.assertIn("application/state/history.json", members)
                self.assertNotIn("configuration/settings/secrets.env", members)
                self.assertFalse(any("movie.mkv" in member for member in members))
            commands = command_log.read_text()
            self.assertIn("docker compose", commands)
            self.assertEqual(commands.count(" stop"), 2)
            self.assertEqual(commands.count(" up -d"), 2)
            self.assertEqual(commands.count("curl "), 2)

    def test_runbook_documents_restore_prerequisites_and_validation(self):
        runbook = (REPO_ROOT / "docs/runbooks/media-01.md").read_text()

        self.assertIn("homelab/media-01", runbook)
        self.assertIn("Restore prerequisites", runbook)
        self.assertIn("PRAGMA integrity_check", runbook)
        self.assertIn("request history", runbook)
        self.assertIn("/srv/media", runbook)
        self.assertIn("/etc/media/secrets.env", runbook)
        self.assertIn("JELLYFIN_API_KEY=<Jellyfin API key>", runbook)
        self.assertIn("root:root", runbook)
        self.assertIn("all three keys", runbook)
        for service in ("Sonarr", "Radarr", "Prowlarr", "Bazarr", "qBittorrent", "cross-seed"):
            self.assertIn(service, runbook)
        self.assertIn("/srv/media-config/cross-seed", runbook)
        self.assertIn("/etc/media/cross-seed-auth.json", runbook)
        self.assertIn("regenerate the runtime", runbook)


if __name__ == "__main__":
    unittest.main()
