import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class MediaGpuPassthroughTerraformTest(unittest.TestCase):
    def test_vm_module_exposes_validated_optional_pci_mapping(self):
        environment_variables = (
            ROOT / "environments/homelab/variables.tf"
        ).read_text()
        module_variables = (ROOT / "modules/vm/variables.tf").read_text()
        module = (ROOT / "modules/vm/main.tf").read_text()

        self.assertIn("pci_mapping", environment_variables)
        self.assertIn("pci_mapping", module_variables)
        self.assertIn('device  = "hostpci0"', module)
        self.assertIn("mapping = hostpci.value", module)

    def test_media_example_uses_an_explicit_named_mapping(self):
        example = (
            ROOT / "environments/homelab/terraform.tfvars.example"
        ).read_text()

        self.assertRegex(
            example, re.compile(r'pci_mapping\s*=\s*"media-intel-uhd-630"')
        )


if __name__ == "__main__":
    unittest.main()
