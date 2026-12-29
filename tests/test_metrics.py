import unittest
from agent import metrics

class MetricsTests(unittest.TestCase):
    def test_exposition(self):
        metrics.poll_success()
        metrics.increment("urbita_cd_dry_runs_success_total")
        self.assertIn("# TYPE urbita_cd_dry_runs_success_total counter", metrics.render())
        self.assertIn("urbita_cd_last_poll_timestamp_seconds ", metrics.render())
