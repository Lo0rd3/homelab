import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class MediaGuestTerraformTest(unittest.TestCase):
    def test_example_declares_required_media_guest_resources(self):
        example = (
            ROOT / "environments/homelab/terraform.tfvars.example"
        ).read_text()

        self.assertIn("vm_id                   = 102", example)
        self.assertIn('guest_name              = "media-01"', example)
        self.assertIn("cpu_cores               = 4", example)
        self.assertIn("memory_mb               = 12288", example)
        self.assertIn("disk_size_gb            = 32", example)
        self.assertIn('ipv4_address            = "192.168.1.6/24"', example)
        self.assertIn('datastore_id = "media"', example)
        self.assertIn("size_gb      = 100", example)

    def test_vm_module_exposes_validated_optional_media_disk(self):
        environment_variables = (
            ROOT / "environments/homelab/variables.tf"
        ).read_text()
        module_variables = (ROOT / "modules/vm/variables.tf").read_text()
        module = (ROOT / "modules/vm/main.tf").read_text()

        self.assertIn("media_disk", environment_variables)
        self.assertIn("media_disk", module_variables)
        self.assertIn('interface    = "scsi1"', module)
        self.assertIn("var.media_disk", module)


if __name__ == "__main__":
    unittest.main()
