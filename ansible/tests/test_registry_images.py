import importlib.util
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "registry_images", ROOT / "scripts/check_registry_images.py"
)
registry = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(registry)


class FixtureHTTP:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, url, headers):
        self.requests.append((url, headers))
        if not self.responses:
            raise AssertionError(f"Unexpected HTTP request: {url}")
        return self.responses.pop(0)


def fixture(name):
    return json.loads((ROOT / "ansible/tests/fixtures/registry" / name).read_text())


class RegistryTest(unittest.TestCase):
    def test_token_endpoint_failure_is_not_reported_as_missing_manifest(self):
        http = FixtureHTTP(
            (401, fixture("challenge.json"), {}),
            (404, {}, {"message": "SECRET-FIXTURE"}),
        )
        with self.assertRaisesRegex(registry.CheckError, "authentication endpoint unavailable") as raised:
            registry.check_image("ghcr.io/example/app:v1.2", request=http)
        self.assertNotIn("manifest not found", str(raised.exception))
        self.assertNotIn("SECRET-FIXTURE", str(raised.exception))

    def test_missing_platform_fails_for_single_manifest_and_index(self):
        for responses in (
            [(200, {}, fixture("manifest.json")),
             (200, {}, {"os": "linux", "architecture": "arm64"})],
            [(200, {}, {**fixture("index.json"), "manifests": []})],
        ):
            with self.subTest(responses=responses):
                with self.assertRaisesRegex(registry.CheckError, "linux/amd64 unavailable"):
                    registry.check_image("ghcr.io/example/app:v1.2",
                                         request=FixtureHTTP(*responses))

    def test_malformed_manifest_fails_with_safe_actionable_error(self):
        for manifest in ({}, {"config": {"digest": "https://SECRET-FIXTURE"}},
                         {"schemaVersion": 2, "config": []},
                         {"schemaVersion": 2, "manifests": ["SECRET-FIXTURE"]},
                         {"schemaVersion": 1, "config": fixture("manifest.json")["config"]}):
            with self.subTest(manifest=manifest):
                http = FixtureHTTP((200, {}, manifest))
                with self.assertRaisesRegex(registry.CheckError, "invalid manifest") as raised:
                    registry.check_image("ghcr.io/example/app:v1.2", request=http)
                self.assertNotIn("SECRET-FIXTURE", str(raised.exception))

    def test_digest_pin_uses_digest_manifest_reference(self):
        digest = "sha256:" + "d" * 64
        http = FixtureHTTP(
            (200, {}, fixture("manifest.json")),
            (200, {}, fixture("config.json")),
        )
        registry.check_image("ghcr.io/example/app@" + digest, request=http)
        self.assertEqual(http.requests[0][0],
                         "https://ghcr.io/v2/example/app/manifests/" + digest)

    def test_anonymous_bearer_challenge_retries_without_printing_token(self):
        http = FixtureHTTP(
            (401, fixture("challenge.json"), {}),
            (200, {}, {"token": "SECRET-FIXTURE"}),
            (200, {}, fixture("manifest.json")),
            (200, {}, fixture("config.json")),
        )
        registry.check_image("ghcr.io/example/app:v1.2", request=http)
        self.assertIn("https://ghcr.io/token?", http.requests[1][0])
        self.assertEqual(http.requests[2][1]["Authorization"], "Bearer SECRET-FIXTURE")
        self.assertEqual(http.responses, [])

    def test_incorrect_version_prefix_and_registry_errors_are_distinct_and_redacted(self):
        for case in fixture("errors.json"):
            with self.subTest(status=case["status"]):
                http = FixtureHTTP((case["status"], {},
                                    {"errors": [{"message": "SECRET-FIXTURE"}]}))
                with self.assertRaises(registry.CheckError) as raised:
                    registry.check_image(
                        "lscr.io/linuxserver/bazarr:1.6.2-ls374", request=http
                    )
                message = str(raised.exception)
                self.assertIn("lscr.io/linuxserver/bazarr:1.6.2-ls374", message)
                self.assertIn(case["message"], message)
                self.assertNotIn("SECRET-FIXTURE", message)
                self.assertNotIn("nonexistent", message)

    def test_multi_platform_index_checks_selected_child_manifest(self):
        http = FixtureHTTP(
            (200, {}, fixture("index.json")),
            (200, {}, fixture("manifest.json")),
            (200, {}, fixture("config.json")),
        )
        registry.check_image("ghcr.io/example/app:v1.2", request=http)
        self.assertEqual(http.requests[1][0],
                         "https://ghcr.io/v2/example/app/manifests/sha256:" + "c" * 64)
        self.assertEqual(http.responses, [])

    def test_valid_tag_checks_config_for_deployment_architecture(self):
        http = FixtureHTTP(
            (200, {}, fixture("manifest.json")),
            (200, {}, fixture("config.json")),
        )
        registry.check_image("jellyfin/jellyfin:12.4", request=http)
        self.assertEqual(http.requests[0][0],
                         "https://registry-1.docker.io/v2/jellyfin/jellyfin/manifests/12.4")
        self.assertIn("/blobs/sha256:", http.requests[1][0])
        self.assertEqual(http.responses, [])


class ChangedImageTest(unittest.TestCase):
    def test_registry_verification_is_explicit_and_reports_missing_image(self):
        with tempfile.TemporaryDirectory() as directory:
            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", directory, *args], text=True
                ).strip()
            git("init", "-q")
            git("config", "user.email", "fixture@example.invalid")
            git("config", "user.name", "Fixture")
            git("commit", "--allow-empty", "-qm", "Base fixture")
            base = git("rev-parse", "HEAD")
            path = Path(directory) / "ansible/compose.yml"
            path.parent.mkdir()
            path.write_text("services:\n  app:\n    image: ghcr.io/example/app:v404\n")
            git("add", ".")
            git("commit", "-qm", "Add pin")
            arguments = ["--repo", directory, "--base", base]
            stderr = io.StringIO()
            with redirect_stderr(stderr), redirect_stdout(io.StringIO()):
                self.assertEqual(registry.main(arguments, request=FixtureHTTP()), 2)
            self.assertIn("--verify", stderr.getvalue())
            stderr = io.StringIO()
            with redirect_stderr(stderr), redirect_stdout(io.StringIO()):
                self.assertEqual(registry.main(
                    arguments + ["--verify"], request=FixtureHTTP((404, {}, {}))
                ), 1)
            self.assertIn("ghcr.io/example/app:v404", stderr.getvalue())
            self.assertIn("manifest not found", stderr.getvalue())

    def test_discovers_split_tags_literal_compose_images_and_template_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", directory, *args], text=True
                ).strip()
            git("init", "-q")
            git("config", "user.email", "fixture@example.invalid")
            git("config", "user.name", "Fixture")
            path = Path(directory) / "ansible/roles/example"
            path.mkdir(parents=True)
            (path / "main.yml").write_text(
                "example_image: prom/prometheus\nexample_image_tag: v3.3.0\n"
                "services:\n  app:\n    image: ghcr.io/example/app:v1\n"
            )
            (path / "compose.yml.j2").write_text(
                'services:\n  app:\n    image: "{{ example_image }}:{{ example_image_tag }}"\n'
            )
            git("add", ".")
            git("commit", "-qm", "Base fixture")
            base = git("rev-parse", "HEAD")
            (path / "main.yml").write_text(
                "example_image: prom/prometheus\nexample_image_tag: v3.4.0\n"
                "services:\n  app:\n    image: ghcr.io/example/app:v2\n"
            )
            (path / "compose.yml.j2").write_text(
                "services:\n  app:\n"
                "    image: ghcr.io/example/literal:v3\n"
                "  fallback:\n    image: \"{{ repo | default('example/fallback') }}"
                ":{{ tag | default('v4') }}\"\n"
            )
            (path / "override.yml").write_text("example_image_tag: v3.5.0\n")
            git("add", ".")
            git("commit", "-qm", "Change pins")
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts/check_registry_images.py"),
                 "--repo", directory, "--base", base, "--list"],
                text=True, capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), [
                "example/fallback:v4", "ghcr.io/example/app:v2",
                "ghcr.io/example/literal:v3", "prom/prometheus:v3.4.0",
                "prom/prometheus:v3.5.0",
            ])

    def test_command_discovers_only_changed_pins_without_registry_access(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", directory, *args], text=True
                ).strip()
            git("init", "-q")
            git("config", "user.email", "fixture@example.invalid")
            git("config", "user.name", "Fixture")
            config = repo / "ansible/roles/example/defaults/main.yml"
            config.parent.mkdir(parents=True)
            config.write_text(
                "example_image: lscr.io/linuxserver/bazarr:1.6.2-ls374\n"
                "other_image: lscr.io/linuxserver/bazarr:v1.6.2-ls374\n"
            )
            git("add", ".")
            git("commit", "-qm", "Base fixture")
            base = git("rev-parse", "HEAD")
            config.write_text(
                "example_image: lscr.io/linuxserver/bazarr:v1.6.2-ls374\n"
                "other_image: lscr.io/linuxserver/bazarr:v1.6.2-ls374\n"
            )
            git("add", ".")
            git("commit", "-qm", "Change pin")
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts/check_registry_images.py"),
                 "--repo", directory, "--base", base, "--list"],
                text=True, capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                result.stdout.strip(), "lscr.io/linuxserver/bazarr:v1.6.2-ls374"
            )
