import hashlib
import io
import os
import shlex
import shutil
import stat
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

from jinja2 import Environment, StrictUndefined
import yaml

ROOT = Path(__file__).resolve().parents[1]


class BackupCollectorTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.environment = Environment(undefined=StrictUndefined)
        self.environment.filters["ternary"] = lambda value, yes, no: yes if value else no
        defaults = yaml.safe_load(
            (ROOT / "roles/backup_orchestrator/defaults/main.yml").read_text()
        )
        defaults["backup_orchestrator_targets"] = [{
            "name": "media-01", "host": "192.0.2.1",
            "repository_prefix": "homelab/media-01",
            "retention": dict(keep_daily=7, keep_weekly=4, keep_monthly=12, keep_yearly=2),
        }]
        defaults["backup_orchestrator_metric_path"] = str(self.root / "backup.prom")
        rendered = self.render("backup_orchestrator", "homelab-backup-run.j2", defaults)
        self.runner = self.root / "collector"
        # Load the actual functions without invoking SSH, Restic, or the main loop.
        self.runner.write_text(rendered.split("\nvalidate_runner_inputs\n", 1)[0])

    def render(self, role, template, variables):
        source = ROOT / "roles" / role / "templates" / template
        return self.environment.from_string(source.read_text()).render(variables)

    def collect(self, archive, validate_manifest=True, validate_archive=True):
        payload = self.root / "payload"
        script = (
            f"source {shlex.quote(str(self.runner))}\n"
            f"current_work={shlex.quote(str(self.root))}\n"
        )
        if validate_archive:
            script += f"validate_archive_members {shlex.quote(str(archive))}\n"
        if validate_manifest:
            script += (
                f"payload={shlex.quote(str(payload))}\n"
                f"mkdir {shlex.quote(str(payload))}\n"
                f"tar --no-same-owner --no-same-permissions -xf "
                f"{shlex.quote(str(archive))} -C {shlex.quote(str(payload))}\n"
                f"validate_manifest {shlex.quote(str(payload))} media-01\n"
            )
        return subprocess.run(
            ["bash", "-c", script], capture_output=True, text=True, timeout=10,
            stdin=subprocess.DEVNULL,
            cwd=self.root, env={**os.environ, "LC_ALL": "C"},
        )

    def produce(self, names, sources=None, symlinks=None, expected_status=0):
        source = self.root / "source"
        source.mkdir()
        for name in names:
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"data for {name}\n")
        for name, target in (symlinks or {}).items():
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(target)
        exports = self.root / "exports"
        exports.mkdir()
        fake_bin = self.root / "bin"
        fake_bin.mkdir()
        docker = fake_bin / "docker"
        docker.write_text("#!/bin/sh\nexit 0\n")
        docker.chmod(0o700)
        variables = {
            "backup_source_export_export_root": str(exports),
            "backup_source_export_target_name": "media-01",
            "backup_source_export_media_compose_path": "/unused/compose.yml",
            "backup_source_export_media_compose_project_name": "media",
            "backup_source_export_media_library_compose_path": "/unused/library.yml",
            "backup_source_export_media_library_compose_project_name": "media-library",
            "backup_source_export_media_health_urls": [],
            "backup_source_export_media_sources": [{
                "source_path": str(source), "relative_path": "configuration/settings",
                "category": "configuration", "mode": "directory",
                "required": True, "exclude_paths": [],
            }],
        }
        if sources is not None:
            variables["backup_source_export_media_sources"] = sources
        exporter = self.root / "exporter"
        exporter.write_text(self.render(
            "backup_source_export", "homelab-media-backup-export.j2", variables
        ))
        result = subprocess.run(
            ["sh", str(exporter)], capture_output=True, timeout=10,
            env={**os.environ, "PATH": f"{fake_bin}:{os.environ['PATH']}"},
        )
        self.assertEqual(result.returncode, expected_status, result.stderr)
        if expected_status:
            self.assertEqual(result.stdout, b"")
            return
        archive = self.root / "export.tar"
        archive.write_bytes(result.stdout)
        return archive

    def media_log_fixture(self):
        variables = yaml.safe_load(
            (ROOT / "inventories/homelab/host_vars/media-01.yml").read_text()
        )
        sources = []
        for source in variables["backup_source_export_media_sources"]:
            if source["relative_path"] not in ("seerr/config", "cross-seed/config"):
                continue
            source = dict(source)
            original = source["source_path"]
            local = self.root / "source" / source["relative_path"]
            source["source_path"] = str(local)
            source["exclude_paths"] = [
                str(local / Path(path).relative_to(original))
                for path in source["exclude_paths"]
            ]
            sources.append(source)
        names = [
            "seerr/config/settings.json", "seerr/config/db/db.sqlite3",
            "seerr/config/requests.json", "seerr/config/logs-archive/keep.json",
            "cross-seed/config/config.js", "cross-seed/config/cross-seed.db",
            "cross-seed/config/admission.json", "cross-seed/config/logs-old/keep.json",
        ]
        return sources, names

    def test_real_media_runtime_log_links_are_pruned_before_collection(self):
        sources, names = self.media_log_fixture()
        log_files = [
            "seerr/config/logs/seerr-2026-12-09.log",
            "cross-seed/config/logs/nested/verbose.log",
        ]
        links = {
            "seerr/config/logs/.machinelogs.json": "missing-machine-log.json",
            "seerr/config/logs/seerr.log": "seerr-2026-12-09.log",
            **{f"cross-seed/config/logs/{level}.current.log": f"{level}.log"
               for level in ("error", "info", "verbose")},
        }
        archive = self.produce(names + log_files, sources, links)
        result = self.collect(archive)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = self.root / "payload"
        for name in names:
            self.assertEqual((payload / name).read_bytes(),
                             (self.root / "source" / name).read_bytes())
        for directory in ("seerr/config/logs", "cross-seed/config/logs"):
            self.assertFalse((payload / directory).exists())
        self.assertFalse(any(path.is_symlink() for path in payload.rglob("*")))

    def test_real_media_nonexcluded_link_still_fails(self):
        sources, names = self.media_log_fixture()
        self.produce(names, sources, {"seerr/config/db/linked.sqlite3": "db.sqlite3"},
                     expected_status=66)

    def test_real_media_log_prefix_sibling_link_still_fails(self):
        sources, names = self.media_log_fixture()
        self.produce(names, sources, {"cross-seed/config/logs-old/link": "../config.js"},
                     expected_status=66)

    def test_real_media_excluded_log_directory_link_is_not_followed(self):
        sources, names = self.media_log_fixture()
        archive = self.produce(names, sources, {
            "seerr/config/logs": "../db",
            "cross-seed/config/logs": "/outside-export",
        })
        result = self.collect(archive)
        self.assertEqual(result.returncode, 0, result.stderr)
        for directory in ("seerr/config/logs", "cross-seed/config/logs"):
            self.assertFalse((self.root / "payload" / directory).exists())

    def test_metric_writer_publishes_readable_nonwritable_timestamps(self):
        # Exercise GNU install as an unprivileged test user. Ignore only chown,
        # which requires root; preserve the real mode and file replacement.
        fake_bin = self.root / "bin"
        fake_bin.mkdir()
        install = fake_bin / "install"
        install.write_text(
            "#!/bin/sh\n"
            '[ "$1 $2 $3 $4" = "-o root -g root" ] || exit 99\n'
            'shift 4\nexec /usr/bin/install "$@"\n'
        )
        install.chmod(0o700)
        for status in (0, 1):
            with self.subTest(status=status):
                result = subprocess.run(
                    ["bash", "-c",
                     f"source {shlex.quote(str(self.runner))}\n"
                     f"load_metric_state\ncurrent_target=media-01\nwrite_metric {status}\n"],
                    env={**os.environ, "PATH": f"{fake_bin}:{os.environ['PATH']}"},
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                metric = self.root / "backup.prom"
                mode = stat.S_IMODE(metric.stat().st_mode)
                self.assertTrue(mode & stat.S_IROTH,
                                f"Packaged non-root node exporter cannot read {mode:o}")
                self.assertEqual(mode, 0o644)
                self.assertFalse(mode & (stat.S_IWGRP | stat.S_IWOTH))
                lines = metric.read_text().splitlines()
                success = next(line for line in lines if line.startswith(
                    'homelab_backup_last_success_timestamp_seconds{target="media-01"} '
                ))
                failure = next(line for line in lines if line.startswith(
                    'homelab_backup_last_failure_timestamp_seconds{target="media-01"} '
                ))
                self.assertGreater(int(success.split()[-1]), 0)
                self.assertEqual(int(failure.split()[-1]) > 0, bool(status))

    def test_real_media_export_with_tricky_filenames_passes_collector(self):
        names = [
            "normal.json", "with spaces.json", "[library].json", "日本語-é.json",
            ".hidden/settings..json", "-option.json",
            "$(touch INJECTED).json", "semi;touch INJECTED;#.json",
            "quote'\".json", "nested [dir]/file name.json", "nested/-",
        ]
        archive = self.produce(names)
        result = self.collect(archive)
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in names:
            self.assertEqual(
                (self.root / "payload/configuration/settings" / name).read_bytes(),
                (self.root / "source" / name).read_bytes(),
            )
        self.assertFalse((self.root / "INJECTED").exists())

    def test_real_media_manifest_with_spaces_passes_collector(self):
        archive = self.produce(["with spaces.json"])
        # Bypass only the archive check to reproduce the independent manifest
        # defect. This archive was just produced from our own regular files.
        result = self.collect(archive, validate_archive=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def dash_archive(self):
        archive = self.root / "dash.tar"
        entries = {
            "-": "TAMPERED CONTENT\n",
            "files": "-\n",
            "checksums.sha256": hashlib.sha256(b"").hexdigest() + "  -\n",
            "manifest": (
                "format_version=1\ntarget=media-01\n"
                "created_at=2026-12-09T00:00:00Z\n"
                "checksum_file=checksums.sha256\nfiles_file=files\n"
            ),
        }
        with tarfile.open(archive, "w") as stream:
            for name, content in entries.items():
                member = tarfile.TarInfo(name)
                data = content.encode()
                member.size = len(data)
                stream.addfile(member, io.BytesIO(data))
        return archive

    def test_collector_rejects_stdin_checksum_bypass(self):
        result = self.collect(self.dash_archive())
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_manifest_independently_rejects_stdin_checksum_bypass(self):
        # A controlled archive isolates the manifest check from archive rejection.
        result = self.collect(self.dash_archive(), validate_archive=False)
        self.assertEqual((self.root / "payload/-").read_text(), "TAMPERED CONTENT\n")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_filename_support_does_not_relax_configuration_validation(self):
        result = subprocess.run(
            ["bash", "-c",
             f"source {shlex.quote(str(self.runner))}\n"
             "is_safe_path homelab/media-01\n"
             "! is_safe_path 'homelab/media [01]'\n"
             "! is_safe_path '$(touch INJECTED)'\n"
             "! is_safe_absolute_path '/tmp/with spaces'\n"],
            cwd=self.root, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / "INJECTED").exists())

    def test_archive_rejects_traversal_links_devices_and_ambiguous_names(self):
        for name, kind in [
            ("../escape", tarfile.REGTYPE), ("/absolute", tarfile.REGTYPE),
            ("/", tarfile.DIRTYPE), ("./../escape", tarfile.REGTYPE),
            ("settings/../escape", tarfile.REGTYPE),
            ("settings/./file", tarfile.REGTYPE), ("settings//file", tarfile.REGTYPE),
            ("settings/back\\slash", tarfile.REGTYPE),
            ("settings/new\nline", tarfile.REGTYPE),
            ("settings/tab\tfile", tarfile.REGTYPE),
            ("settings/link", tarfile.SYMTYPE), ("settings/hard", tarfile.LNKTYPE),
            ("settings/device", tarfile.CHRTYPE), ("settings/pipe", tarfile.FIFOTYPE),
        ]:
            with self.subTest(name=name, kind=kind):
                archive = self.root / "malicious.tar"
                with tarfile.open(archive, "w") as stream:
                    member = tarfile.TarInfo(name)
                    member.type = kind
                    member.linkname = "../../escape"
                    stream.addfile(member)
                result = self.collect(archive, validate_manifest=False)
                self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_archive_rejects_duplicate_and_aliased_members(self):
        for names in [("settings/file", "settings/file"),
                      ("settings/file", "./settings/file"),
                      ("settings/", "./settings/")]:
            with self.subTest(names=names):
                archive = self.root / "duplicates.tar"
                with tarfile.open(archive, "w") as stream:
                    for name in names:
                        member = tarfile.TarInfo(name)
                        if name.endswith("/"):
                            member.type = tarfile.DIRTYPE
                        stream.addfile(member)
                result = self.collect(archive, validate_manifest=False)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("duplicate members", result.stderr)

    def test_manifest_still_rejects_tampering(self):
        archive = self.produce(["with spaces.json"])
        original = archive.read_bytes()
        for control, content in [
            ("files", "../escape\n"),
            ("files", "/absolute\n"),
            ("files", "configuration/settings/../escape\n"),
            ("files", "configuration//settings/with spaces.json\n"),
            ("files", "configuration/settings/with spaces.json\n" * 2),
            ("checksums.sha256", ""),
            ("checksums.sha256", "0" * 64 + "  ../escape\n"),
            ("checksums.sha256",
             "0" * 64 + "  configuration/settings/with spaces.json\n"),
            ("checksums.sha256", (
                hashlib.sha256(b"data for with spaces.json\n").hexdigest()
                + "  configuration/settings/with spaces.json\n"
            ) * 2),
            ("manifest", "format_version=999\n"),
            ("undeclared", "unlisted data\n"),
        ]:
            with self.subTest(control=control):
                payload = self.root / "payload"
                if payload.exists():
                    # Only remove files made by this fixture.
                    shutil.rmtree(payload)
                with tarfile.open(fileobj=io.BytesIO(original)) as source:
                    with tarfile.open(archive, "w") as destination:
                        for member in source:
                            if member.name.removeprefix("./") != control:
                                destination.addfile(
                                    member, source.extractfile(member) if member.isfile() else None
                                )
                        member = tarfile.TarInfo(control)
                        data = content.encode()
                        member.size = len(data)
                        destination.addfile(member, io.BytesIO(data))
                result = self.collect(archive)
                self.assertNotEqual(result.returncode, 0, result.stdout)
