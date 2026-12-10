import unittest
from pathlib import Path

import yaml
from jinja2 import Environment, StrictUndefined

from media_backup_coverage import check_coverage, within


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/media-backup"


class MediaBackupCoverageTest(unittest.TestCase):
    def test_runtime_log_exclusions_preserve_persistent_media_data(self):
        variables = yaml.safe_load(
            (ROOT / "inventories/homelab/host_vars/media-01.yml").read_text()
        )
        sources = variables["backup_source_export_media_sources"]
        exclusions = variables["backup_source_export_media_exclusion_reasons"]
        expected = {
            "/var/lib/media/seerr/config": ["settings.json", "db/db.sqlite3",
                                           "requests.json", "logs-archive/keep.json"],
            "/srv/media-config/cross-seed": ["config.js", "cross-seed.db",
                                           "admission.json", "logs-old/keep.json"],
        }
        for root, persistent_files in expected.items():
            source = next(item for item in sources if item["source_path"] == root)
            self.assertEqual(source["mode"], "directory")
            self.assertEqual(source["exclude_paths"], [f"{root}/logs"])
            self.assertTrue(exclusions[f"{root}/logs"].strip())
            for name in persistent_files:
                path = f"{root}/{name}"
                self.assertTrue(within(path, root))
                self.assertFalse(any(within(path, excluded) for excluded in exclusions))

    def test_rendered_media_projects_have_service_backup_coverage(self):
        variables = {}
        for role in ("media_guest", "media_library"):
            variables.update(yaml.safe_load(
                (ROOT / f"roles/{role}/defaults/main.yml").read_text()
            ))
        for group in ("all", "debian", "docker_hosts"):
            variables.update(yaml.safe_load(
                (ROOT / f"inventories/homelab/group_vars/{group}.yml").read_text()
            ))
        variables.update(yaml.safe_load(
            (ROOT / "inventories/homelab/host_vars/media-01.yml").read_text()
        ))
        # Rendering needs only this non-secret Guest fact, not a live fact query.
        variables["ansible_facts"] = {"getent_group": {"render": ["x", "109"]}}
        environment = Environment(undefined=StrictUndefined)
        projects = {}
        for project, role in (("media", "media_guest"), ("media-library", "media_library")):
            template = (ROOT / f"roles/{role}/templates/compose.yml.j2").read_text()
            projects[project] = yaml.safe_load(
                environment.from_string(template).render(variables)
            )

        exclusions = variables.get("backup_source_export_media_exclusion_reasons", {})
        excluded_paths = set(variables["backup_source_export_media_excluded_paths"])
        for source in variables["backup_source_export_media_sources"]:
            excluded_paths.update(source.get("exclude_paths", []))
        self.assertEqual(
            excluded_paths,
            {path for path in exclusions if not path.startswith("volume:")},
        )
        check_coverage(
            projects,
            variables["backup_source_export_media_sources"],
            exclusions,
        )

    def test_backup_covers_new_application_and_shared_read_only_mount(self):
        fixture = yaml.safe_load((FIXTURES / "covered.yml").read_text())

        check_coverage(**fixture)

    def test_explicit_exclusions_cover_application_media_and_named_volume(self):
        fixture = yaml.safe_load((FIXTURES / "excluded.yml").read_text())

        check_coverage(**fixture)

    def test_backup_cannot_hide_undocumented_excluded_files(self):
        fixture = yaml.safe_load((FIXTURES / "covered.yml").read_text())
        fixture["sources"][0]["exclude_paths"] = ["/srv/media-config/new-app/token"]

        with self.assertRaisesRegex(ValueError, "exclusion.*reason.*token"):
            check_coverage(**fixture)

    def test_partial_or_sibling_coverage_does_not_cover_application_data(self):
        for path, mode in (
            ("/srv/media-config/new-app/database", "directory"),
            ("/srv/media-config/new", "directory"),
            ("/srv/media-config", "file"),
        ):
            with self.subTest(path=path, mode=mode):
                fixture = yaml.safe_load((FIXTURES / "uncovered.yml").read_text())
                fixture["sources"] = [{"source_path": path, "mode": mode}]
                with self.assertRaisesRegex(ValueError, "uncovered"):
                    check_coverage(**fixture)

    def test_read_only_application_data_still_requires_coverage(self):
        fixture = yaml.safe_load((FIXTURES / "uncovered.yml").read_text())
        fixture["projects"]["media-library"]["services"]["new-app"]["volumes"] = [
            "/srv/media-config/new-app:/config:ro",
        ]
        with self.assertRaisesRegex(ValueError, "uncovered"):
            check_coverage(**fixture)

    def test_named_volume_requires_its_own_documented_exclusion(self):
        for mount in ("app-state:/config", {
            "type": "volume", "source": "app-state", "target": "/config",
        }):
            with self.subTest(mount=mount):
                fixture = yaml.safe_load((FIXTURES / "uncovered.yml").read_text())
                project = fixture["projects"]["media-library"]
                project["volumes"] = {"app-state": {"name": "external-app-state"}}
                project["services"]["new-app"]["volumes"] = [mount]
                # A host directory does not cover a Docker-managed named volume.
                fixture["sources"] = [{"source_path": "/", "mode": "directory"}]
                with self.assertRaisesRegex(ValueError, "volume:external-app-state"):
                    check_coverage(**fixture)
                fixture["exclusions"]["volume:external-app-state"] = "Disposable fixture data."
                check_coverage(**fixture)

    def test_anonymous_or_relative_mount_cannot_bypass_comparison(self):
        for mount in ("/config", {"type": "volume", "target": "/config"}, "./data:/config"):
            with self.subTest(mount=mount):
                fixture = yaml.safe_load((FIXTURES / "uncovered.yml").read_text())
                fixture["projects"]["media-library"]["services"]["new-app"]["volumes"] = [mount]
                with self.assertRaises(ValueError):
                    check_coverage(**fixture)

    def test_exclusion_requires_a_nonempty_reason(self):
        for reason in ("", "  ", None):
            with self.subTest(reason=reason):
                fixture = yaml.safe_load((FIXTURES / "excluded.yml").read_text())
                fixture["exclusions"]["/srv/media-config/new-app"] = reason
                with self.assertRaisesRegex(ValueError, "exclusion needs a reason"):
                    check_coverage(**fixture)

    def test_documented_excluded_file_passes(self):
        fixture = yaml.safe_load((FIXTURES / "covered.yml").read_text())
        fixture["sources"][0]["exclude_paths"] = ["/srv/media-config/new-app/token"]
        fixture["exclusions"]["/srv/media-config/new-app/token"] = "Externally supplied secret."
        check_coverage(**fixture)

    def test_new_stateful_application_without_coverage_fails(self):
        fixture = yaml.safe_load((FIXTURES / "uncovered.yml").read_text())

        with self.assertRaisesRegex(
            ValueError, "media-library/new-app.*uncovered.* /srv/media-config/new-app"
        ):
            check_coverage(**fixture)


if __name__ == "__main__":
    unittest.main()
