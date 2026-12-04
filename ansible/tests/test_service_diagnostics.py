import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
import urllib.response
from email.message import Message
from pathlib import Path
from unittest.mock import patch


MODULE_PATH = Path(__file__).resolve().parents[1] / "tools/service_diagnostics.py"
SPEC = importlib.util.spec_from_file_location("service_diagnostics", MODULE_PATH)
diagnostics = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(diagnostics)

FAKE_KEY = "0123456789abcdef0123456789abcdef"


class ServiceDiagnosticsTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.key_file = Path(self.directory.name) / "api-key"
        self.key_file.write_text(FAKE_KEY + "\n")
        self.key_file.chmod(0o600)

    def invoke(self, service, response=None, *, body=None, failure=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        requests = []

        def open_url(request, *, timeout):
            requests.append((request, timeout))
            if failure is not None:
                raise failure
            return io.BytesIO(body if body is not None else json.dumps(response).encode())

        result = diagnostics.main(
            [service, "--credential-file", str(self.key_file)],
            open_url=open_url, stdout=stdout, stderr=stderr,
        )
        return result, stdout.getvalue(), stderr.getvalue(), requests

    def test_prowlarr_prints_only_indexer_counts(self):
        result, output, error, requests = self.invoke("prowlarr", [
            {
                "id": 1, "name": "fake-secret-indexer-name", "enable": True,
                "fields": [
                    {"name": "apiKey", "value": FAKE_KEY},
                    {"name": "password", "value": "fake-secret-password"},
                ],
                "url": "https://fake-user:fake-password@example.invalid",
                "headers": {"Authorization": "fake-secret-header"},
                "cookie": "fake-secret-cookie",
            },
            {"id": 2, "enable": False},
        ])
        self.assertEqual(result, 0)
        self.assertEqual(json.loads(output), {
            "service": "prowlarr", "indexers_total": 2, "indexers_enabled": 1,
        })
        self.assertEqual(error, "")
        self.assertNotIn(FAKE_KEY, output)
        self.assertNotIn("fake-secret", output)
        self.assertEqual(requests[0][0].full_url, "https://prowlarr.idios/api/v1/indexer")
        self.assertEqual(requests[0][0].get_header("X-api-key"), FAKE_KEY)
        self.assertEqual(requests[0][1], 10)

    def test_bazarr_prints_only_integration_states_and_provider_count(self):
        response = {
            "general": {
                "use_sonarr": True, "use_radarr": False,
                "enabled_providers": ["embeddedsubtitles", "subf2m"],
                "api_key": FAKE_KEY,
                "base_url": "https://fake-user:fake-password@example.invalid",
            },
            "auth": {"username": "fake-secret-user", "password": "fake-secret-password"},
            "sonarr": {"apikey": "fake-secret-sonarr-key"},
            "radarr": {"apikey": "fake-secret-radarr-key"},
            "subdl": {"api_key": "fake-secret-provider-key"},
            "opensubtitlescom": {"password": "fake-secret-provider-password"},
            "headers": {"Authorization": "fake-secret-header"},
            "cookies": "fake-secret-cookie",
        }
        result, output, error, requests = self.invoke("bazarr", response)
        self.assertEqual(result, 0)
        self.assertEqual(json.loads(output), {
            "service": "bazarr", "sonarr_enabled": True, "radarr_enabled": False,
            "providers_enabled": 2,
        })
        self.assertEqual(error, "")
        self.assertNotIn(FAKE_KEY, output)
        self.assertNotIn("fake-secret", output)
        self.assertEqual(requests[0][0].full_url, "https://bazarr.idios/api/system/settings")

    def test_unexpected_shapes_and_secret_text_in_allowlisted_fields_fail_closed(self):
        cases = [
            ("prowlarr", {"error": FAKE_KEY}),
            ("prowlarr", [{"enable": FAKE_KEY}]),
            ("prowlarr", [{"enable": 1}]),
            ("prowlarr", [{}]),
            ("prowlarr", [FAKE_KEY]),
            ("bazarr", {"general": {"use_sonarr": FAKE_KEY, "use_radarr": False,
                                    "enabled_providers": []}}),
            ("bazarr", {"general": {"use_sonarr": True, "use_radarr": 1,
                                    "enabled_providers": []}}),
            ("bazarr", {"general": {"use_sonarr": True, "use_radarr": False,
                                    "enabled_providers": FAKE_KEY}}),
            ("bazarr", {"general": {"use_sonarr": True, "use_radarr": False,
                                    "enabled_providers": [{}]}}),
            ("bazarr", {"general": []}),
            ("bazarr", {"error": FAKE_KEY}),
        ]
        for service, payload in cases:
            with self.subTest(service=service, payload=payload):
                result, output, error, _ = self.invoke(service, payload)
                self.assertEqual(result, 1)
                self.assertEqual(output, "")
                self.assertEqual(error, "diagnostic failed: invalid_response\n")

    def test_insecure_credential_permissions_stop_before_any_request(self):
        for mode in (0o644, 0o640, 0o604, 0o666, 0o700, 0o000):
            with self.subTest(mode=oct(mode)):
                self.key_file.chmod(mode)
                result, output, error, requests = self.invoke("prowlarr", [])
                self.assertEqual((result, output, error, requests), (
                    1, "", "diagnostic failed: credential_file\n", [],
                ))
        self.key_file.chmod(0o400)
        self.assertEqual(self.invoke("prowlarr", [])[0], 0)

    def test_links_and_non_files_are_not_credential_sources(self):
        source = self.key_file
        symlink = source.parent / "symlink"
        symlink.symlink_to(source)
        hardlink = source.parent / "hardlink"
        os.link(source, hardlink)
        for path in (source, symlink, hardlink, source.parent, source.parent / "missing"):
            with self.subTest(path=path):
                self.key_file = path
                result, output, error, requests = self.invoke("prowlarr", [])
                self.assertEqual((result, output, error, requests), (
                    1, "", "diagnostic failed: credential_file\n", [],
                ))

    def test_fifo_is_rejected_without_waiting_for_a_writer(self):
        fifo = self.key_file.parent / "fifo"
        os.mkfifo(fifo, 0o600)
        process = subprocess.run(
            [sys.executable, str(MODULE_PATH), "prowlarr",
             "--credential-file", str(fifo)],
            capture_output=True, text=True, timeout=3,
        )
        self.assertEqual(process.returncode, 1)
        self.assertEqual(process.stdout, "")
        self.assertEqual(process.stderr, "diagnostic failed: credential_file\n")

    def test_invalid_key_contents_stop_before_any_request(self):
        for contents in (
            b"", b"fake-secret-password", b"k" * 32,
            FAKE_KEY.encode() + b"\r\nCookie: fake-secret-cookie",
            b"\xff" * 32, b"a" * 100_000,
        ):
            with self.subTest(contents=contents[:40]):
                self.key_file.write_bytes(contents)
                result, output, error, requests = self.invoke("prowlarr", [])
                self.assertEqual((result, output, error, requests), (
                    1, "", "diagnostic failed: credential_file\n", [],
                ))

    def test_request_errors_never_print_response_bodies_headers_urls_or_exceptions(self):
        failures = [
            urllib.error.HTTPError(
                "https://fake-user:fake-password@example.invalid", code,
                "fake-secret-reason", {"Set-Cookie": "fake-secret-cookie"},
                io.BytesIO(FAKE_KEY.encode()),
            )
            for code in (301, 302, 307, 308, 401, 403, 429, 500)
        ] + [
            urllib.error.URLError("fake-secret-network-error"),
            TimeoutError(FAKE_KEY),
            RuntimeError("fake-secret-unexpected-error"),
        ]
        for failure in failures:
            with self.subTest(failure=type(failure), code=getattr(failure, "code", None)):
                result, output, error, _ = self.invoke("prowlarr", failure=failure)
                self.assertEqual((result, output, error), (
                    1, "", "diagnostic failed: request_failed\n",
                ))

    def test_malformed_and_oversized_responses_never_print_raw_content(self):
        for body in (
            b"", b"<html>fake-secret-cookie</html>",
            b'{"error": "' + FAKE_KEY.encode(),
            b"\xfffake-secret-password",
            b" " * (1024 * 1024) + b"[]",
        ):
            with self.subTest(body=body[:40]):
                result, output, error, _ = self.invoke("prowlarr", body=body)
                self.assertEqual((result, output, error), (
                    1, "", "diagnostic failed: invalid_response\n",
                ))

    def test_cli_errors_do_not_echo_secret_arguments_or_paths(self):
        for arguments in (
            [FAKE_KEY],
            ["prowlarr", "--api-key=" + FAKE_KEY],
            ["bazarr", "--url=https://fake-user:fake-password@example.invalid"],
            ["prowlarr", "--credential-file", str(self.key_file), FAKE_KEY],
            ["prowlarr", "--credential-file"],
        ):
            with self.subTest(arguments=arguments):
                process = subprocess.run(
                    [sys.executable, str(MODULE_PATH), *arguments],
                    capture_output=True, text=True, timeout=3,
                    cwd=self.directory.name,
                )
                self.assertEqual((process.returncode, process.stdout, process.stderr), (
                    2, "", "diagnostic failed: invalid_arguments\n",
                ))

    def test_default_transport_never_follows_redirects_with_the_api_key(self):
        for code in (301, 302, 303, 307, 308):
            requests = []

            def fake_https_open(handler, request):
                requests.append(request)
                headers = Message()
                if len(requests) == 1:
                    headers["Location"] = "https://fake-attacker.invalid/" + FAKE_KEY
                    response = urllib.response.addinfourl(
                        io.BytesIO(FAKE_KEY.encode()), headers, request.full_url, code,
                    )
                else:
                    response = urllib.response.addinfourl(
                        io.BytesIO(b"[]"), headers, request.full_url, 200,
                    )
                response.msg = "fake-secret-reason"
                return response

            with self.subTest(code=code), patch.dict(os.environ, {}, clear=True), patch.object(
                urllib.request.HTTPSHandler, "https_open", fake_https_open,
            ):
                stdout, stderr = io.StringIO(), io.StringIO()
                result = diagnostics.main(
                    ["prowlarr", "--credential-file", str(self.key_file)],
                    stdout=stdout, stderr=stderr,
                )
                self.assertEqual((result, stdout.getvalue(), stderr.getvalue()), (
                    1, "", "diagnostic failed: request_failed\n",
                ))
                self.assertEqual(len(requests), 1)

    def test_default_transport_does_not_send_credentials_to_environment_proxies(self):
        requests = []

        def fake_https_open(handler, request):
            requests.append(request)
            response = urllib.response.addinfourl(
                io.BytesIO(b"[]"), Message(), request.full_url, 200,
            )
            response.msg = "OK"
            return response

        with patch.dict(os.environ, {
            "https_proxy": "http://fake-proxy.invalid:3128",
            "HTTPS_PROXY": "http://fake-proxy.invalid:3128",
        }, clear=True), patch.object(
            urllib.request.HTTPSHandler, "https_open", fake_https_open,
        ):
            stdout, stderr = io.StringIO(), io.StringIO()
            result = diagnostics.main(
                ["prowlarr", "--credential-file", str(self.key_file)],
                stdout=stdout, stderr=stderr,
            )
        self.assertEqual(result, 0)
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].host, "prowlarr.idios")
        self.assertEqual(requests[0].get_method(), "GET")

    def test_error_stream_cleanup_cannot_print_exception_text(self):
        class BrokenStream:
            def close(self):
                raise RuntimeError("fake-secret-close-error")

        failure = urllib.error.HTTPError(
            "https://fake-user:fake-password@example.invalid", 500,
            "fake-secret-reason", {}, BrokenStream(),
        )
        result, output, error, _ = self.invoke("prowlarr", failure=failure)
        self.assertEqual((result, output, error), (
            1, "", "diagnostic failed: request_failed\n",
        ))


if __name__ == "__main__":
    unittest.main()
