import unittest
from pathlib import Path

from jinja2 import Environment


ROOT = Path(__file__).resolve().parents[1]


class MediaLibraryBootstrapTest(unittest.TestCase):
    def test_quality_profile_allows_only_1080p_and_uses_highest_1080p_cutoff(self):
        source = (
            ROOT
            / "roles/media_library/templates/bootstrap.py.j2"
        ).read_text()
        rendered = Environment().from_string(source).render(
            media_library_runtime_secret_file="/etc/media/secrets.env",
            media_library_sonarr_port=8989,
            media_library_radarr_port=7878,
        )
        namespace = {"__name__": "media_library_bootstrap_test"}
        exec(compile(rendered, "bootstrap.py", "exec"), namespace)
        servarr = namespace["Servarr"]("Sonarr", 8989, "a" * 32)
        profile_items = [
            {
                "quality": {"id": 8, "name": "HDTV-1080p"},
                "allowed": True,
            },
            {
                "quality": {"id": 9, "name": "WEBDL-1080p"},
                "allowed": True,
            },
            {
                "quality": {"id": 10, "name": "Bluray-1080p"},
                "allowed": True,
            },
            {
                "quality": {"id": 11, "name": "Bluray-2160p"},
                "allowed": True,
            },
        ]

        cutoff = servarr.configure_quality_items(profile_items)

        self.assertEqual(cutoff, 10)
        self.assertEqual(
            [item["allowed"] for item in profile_items],
            [True, True, True, False],
        )


if __name__ == "__main__":
    unittest.main()
