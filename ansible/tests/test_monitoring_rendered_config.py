import unittest
import json
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
import yaml


ROOT = Path(__file__).resolve().parents[1]


class RenderedPrometheusConfigTest(unittest.TestCase):
    def test_rendered_configuration_is_valid_and_has_managed_targets(self):
        template_dir = ROOT / "roles/monitoring/templates/prometheus"
        env = Environment(loader=FileSystemLoader(template_dir))
        env.filters["to_json"] = json.dumps
        template = env.get_template("prometheus.yml.j2")
        rendered = template.render(
            monitoring_prometheus_extra_node_exporter_targets=[
                "192.168.1.4:9100",
                "192.168.1.1:9100",
                "192.168.1.252:9100",
            ]
        )
        config = yaml.safe_load(rendered)

        self.assertEqual(config["global"]["scrape_interval"], "30s")
        self.assertEqual(config["scrape_configs"][1]["job_name"], "node_exporter")
        targets = config["scrape_configs"][1]["static_configs"][0]["targets"]
        self.assertIn("192.168.1.1:9100", targets)
        self.assertIn("192.168.1.252:9100", targets)
        self.assertNotIn("192.168.1.51:9100", targets)


if __name__ == "__main__":
    unittest.main()
