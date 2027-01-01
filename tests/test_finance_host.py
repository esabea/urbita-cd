import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent import finance_host as host


class FinanceHostTests(unittest.TestCase):
    def setUp(self):
        self.old, self.new = ["ghcr.io/esabea/urbita-finance@sha256:"+c*64 for c in "ab"]
        self.request = dict(service="urbita-finance", mode="activate", image=self.new, prepare_run_id=10, prepare_attempt=1)
        self.approval = dict(previous=self.old, image=self.new, run=10, attempt=1)
        self.enterContext(patch.dict(os.environ, CD_FINANCE_ACTIVATE_ENABLED="1",
                                    CD_PREPARE_ENABLED="1", CD_FINANCE_PREPARE_ID="10-1", CD_FINANCE_VERIFIED_PREVIOUS=self.old,
                                    CD_FINANCE_VERIFIED_CANDIDATE=self.new))
        self.enterContext(patch("os.geteuid", return_value=0))

    def check(self):
        host.check_host(host.STATE, host.DIRECTORY, self.request, self.approval)

    def test_require_exact_target_and_pair(self):
        with self.assertRaises(RuntimeError):
            host.check_host(host.STATE, Path("/tmp"), self.request, self.approval)
        with patch.dict(os.environ, CD_PREPARE_ENABLED="0"), self.assertRaises(RuntimeError):
            self.check()
        with patch.dict(os.environ, CD_FINANCE_VERIFIED_PREVIOUS=self.new), self.assertRaises(RuntimeError):
            self.check()
        self.request["image"] = self.old
        with self.assertRaises(RuntimeError):
            self.check()

    def test_exact_prepare_only(self):
        for other in ("", "10-2", "11-1"):
            with patch.dict(os.environ, CD_FINANCE_PREPARE_ID=other), self.assertRaisesRegex(RuntimeError, "PREPARE"):
                self.check()
        self.approval["attempt"] = 2
        with self.assertRaisesRegex(RuntimeError, "PREPARE"):
            self.check()

    def test_untrusted_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp)/"compose.yaml"
            file.touch()
            file.chmod(0o666)
            with self.assertRaises(RuntimeError):
                host._trusted(file)
            link = Path(tmp)/"alias"
            link.symlink_to(file)
            with self.assertRaises(RuntimeError):
                host._trusted(link)

    @patch("agent.finance_host._trusted")
    @patch("agent.finance_host.inspect_compose")
    def test_persistence(self, inspect, trusted):
        with tempfile.TemporaryDirectory() as tmp, patch.object(host, "DIRECTORY", Path(tmp)):
            inspect.return_value = {"images":dict(finance=self.old, importer=self.new)}
            with self.assertRaisesRegex(RuntimeError, "Persisted"):
                self.check()
            inspect.return_value = {"images":dict(finance=self.old, importer=self.old)}
            self.check()
            self.assertEqual(list(Path(tmp).iterdir()), [])
            with patch("os.replace", side_effect=PermissionError), self.assertRaises(PermissionError):
                self.check()
