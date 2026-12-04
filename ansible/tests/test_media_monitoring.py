import json
import unittest
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
import yaml


ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent


class MediaMonitoringTest(unittest.TestCase):
    def setUp(self):
        template_root = ROOT / "roles/monitoring/templates"
        self.env = Environment(loader=FileSystemLoader(template_root))
        self.env.filters["to_json"] = json.dumps

    def test_prometheus_scrapes_media_node_and_container_metrics(self):
        rendered = self.env.get_template("prometheus/prometheus.yml.j2").render(
            monitoring_prometheus_extra_node_exporter_targets=[
                "192.168.1.6:9100"
            ],
            monitoring_prometheus_cadvisor_targets=[
                "cadvisor:8080",
                "192.168.1.6:8080",
            ],
        )
        config = yaml.safe_load(rendered)
        jobs = {job["job_name"]: job for job in config["scrape_configs"]}

        node_targets = jobs["node_exporter"]["static_configs"][0]["targets"]
        container_targets = jobs["cadvisor"]["static_configs"][0]["targets"]
        self.assertIn("192.168.1.6:9100", node_targets)
        self.assertIn("192.168.1.6:8080", container_targets)

    def test_media_guest_exposes_node_and_container_metrics(self):
        playbook = (ROOT / "playbooks/media.yml").read_text()
        site = (ROOT / "playbooks/site.yml").read_text()
        media_vars = (
            ROOT / "inventories/homelab/host_vars/media-01.yml"
        ).read_text()
        defaults = (ROOT / "roles/cadvisor/defaults/main.yml").read_text()

        self.assertIn("role: cadvisor", playbook)
        self.assertIn("role: cadvisor", site)
        self.assertIn("node_exporter_web_listen_host: 0.0.0.0", media_vars)
        self.assertIn("cadvisor_listen_address: 192.168.1.6", media_vars)
        self.assertIn("cadvisor_image_tag:", defaults)

    def test_rules_detect_media_disk_and_retention_failures(self):
        rendered = self.env.get_template(
            "prometheus/rules/system.rules.yml.j2"
        ).render()
        rules = yaml.safe_load(rendered)["groups"][0]["rules"]
        alerts = {rule["alert"]: rule for rule in rules if "alert" in rule}

        self.assertIn("MediaDiskWarning", alerts)
        self.assertIn("MediaDiskCritical", alerts)
        self.assertIn("MediaBackupFailed", alerts)
        self.assertIn("MediaRetentionFailed", alerts)
        self.assertIn(">= 75", alerts["MediaDiskWarning"]["expr"])
        self.assertIn(">= 90", alerts["MediaDiskCritical"]["expr"])
        self.assertIn(
            'target="media-01"',
            alerts["MediaBackupFailed"]["expr"],
        )
        self.assertIn(
            "homelab_media_retention_last_failure_timestamp_seconds",
            alerts["MediaRetentionFailed"]["expr"],
        )

    def test_media_dashboard_has_required_views_and_disk_thresholds(self):
        dashboard_path = (
            ROOT
            / "roles/monitoring/files/grafana/dashboards/infrastructure"
            / "media-service.json"
        )
        dashboard = json.loads(dashboard_path.read_text())
        panels = {panel["title"]: panel for panel in dashboard["panels"]}

        for title in (
            "Media Service health",
            "Media containers",
            "Media disk used",
            "Media backup state",
            "Media retention failure state",
        ):
            self.assertIn(title, panels)

        steps = panels["Media disk used"]["fieldConfig"]["defaults"][
            "thresholds"
        ]["steps"]
        self.assertEqual(
            steps,
            [
                {"color": "green", "value": None},
                {"color": "yellow", "value": 75},
                {"color": "red", "value": 90},
            ],
        )

    def test_failure_alerts_filter_successful_results(self):
        rendered = self.env.get_template(
            "prometheus/rules/system.rules.yml.j2"
        ).render()
        rules = yaml.safe_load(rendered)["groups"][0]["rules"]
        alerts = {rule["alert"]: rule for rule in rules if "alert" in rule}

        for name in ("MediaBackupFailed", "MediaRetentionFailed"):
            with self.subTest(alert=name):
                # Alert expressions activate for every returned series, even 0.
                self.assertNotIn("> bool", alerts[name]["expr"])

    def test_alertmanager_has_no_external_notification_delivery(self):
        rendered = self.env.get_template(
            "alertmanager/alertmanager.yml.j2"
        ).render()
        config = yaml.safe_load(rendered)

        self.assertEqual(config["route"]["receiver"], "grafana-local")
        self.assertEqual(config["receivers"], [{"name": "grafana-local"}])

    def test_runbook_documents_targets_and_retention_metric_contract(self):
        runbook = (REPO_ROOT / "docs/runbooks/monitoring-01.md").read_text()

        self.assertIn("192.168.1.6:8080", runbook)
        self.assertIn(
            "homelab_media_retention_last_success_timestamp_seconds", runbook
        )
        self.assertIn(
            "homelab_media_retention_last_failure_timestamp_seconds", runbook
        )
        self.assertIn("does not deliver", runbook)
        self.assertIn("webhook", runbook)


if __name__ == "__main__":
    unittest.main()
