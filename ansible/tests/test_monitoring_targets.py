import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class MonitoringTargetTest(unittest.TestCase):
    def test_node_exporter_targets_are_managed_and_documented(self):
        inventory = (ROOT / "inventories/homelab/group_vars/monitoring.yml").read_text()
        target_config = inventory.split("monitoring_prometheus_extra_node_exporter_targets:", 1)[1].split("\n\n", 1)[0]
        runbook = (ROOT.parent / "docs/runbooks/monitoring-01.md").read_text()

        self.assertNotIn("192.168.1.51:9100", target_config)
        self.assertIn("192.168.1.1:9100", target_config)
        self.assertIn("192.168.1.252:9100", target_config)
        self.assertIn("192.168.1.1:9100", runbook)
        self.assertIn("192.168.1.252:9100", runbook)
        self.assertIn("192.168.1.51:9100` address is not a target", runbook)


if __name__ == "__main__":
    unittest.main()
