import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent import dispatcher, restricted_executor as executor
from agent.requests import initialize, pending


class BoundaryTests(unittest.TestCase):
    def read(self, data, uid=None):
        sender, receiver = socket.socketpair()
        with sender, receiver:
            sender.sendall(data)
            sender.shutdown(socket.SHUT_WR)
            return executor.read_number(receiver, os.getuid() if uid is None else uid)

    def test_peer(self):
        self.assertEqual(self.read(b"123"), 123)
        with self.assertRaises(PermissionError):
            self.read(b"123", os.getuid()+1)

    def test_no_arguments(self):
        for value in (b"", b"01", b"-2", b"42\n", b"42 /tmp", b"42;id",
                      b"42\x00", b"9"*19, b"1"*21, b'{"number":42}'):
            with self.assertRaises(ValueError):
                self.read(value)

    @patch("agent.dispatcher.notify", return_value=True)
    @patch("agent.dispatcher.api")
    def test_discovery_only(self, api, notify):
        api.return_value = [dict(number=50,title="CD prepare 1-1"),
                            dict(number=49,title="CD prepare 2-1",pull_request={}),
                            dict(number=48,title="CD prepare 3-1")]
        seen = set()
        for _ in range(2):
            dispatcher.scan("fixture", 48, seen)
        notify.assert_called_once_with(50)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name)/"db"
        initialize(self.db)
        self.enterContext(patch.object(executor, "DB", self.db))
        self.issue = dict(number=42, state="open", title="CD prepare 1-1")
        self.request = dict(run_id=1, attempt=1, mode="prepare", service="urbita-finance")

    @patch("agent.restricted_executor.process_issue")
    @patch("agent.restricted_executor.authorize")
    @patch("agent.restricted_executor.api")
    def test_denials(self, api, authorize, process):
        api.return_value = self.issue
        with self.assertRaises(ValueError):
            executor.handle(42, "fixture", b"x"*32, 42)
        api.assert_not_called()
        authorize.side_effect = ValueError("unverified")
        with self.assertRaises(ValueError):
            executor.handle(42, "fixture", b"x"*32, 40)
        authorize.side_effect = None
        for number, changes in enumerate((dict(mode="activate"), dict(service="urbita-auth")), 42):
            authorize.return_value = dict(self.request, run_id=number, **changes)
            api.return_value = dict(self.issue, number=number, title="CD {mode} {run_id}-1".format(**authorize.return_value))
            with patch.object(executor, "flush_results"):
                self.assertFalse(executor.handle(number, "fixture", b"x"*32, 40))
        self.assertEqual(len(pending(self.db)), 2)
        process.assert_not_called()

    @patch("agent.restricted_executor.flush_results")
    @patch("agent.restricted_executor.authorize")
    @patch("agent.restricted_executor.api")
    @patch("agent.poller.prepare")
    @patch.dict(os.environ, CD_PREPARE_ENABLED="1")
    def test_interrupted_or_failed_request_not_repeated(self, prepare, api, authorize, flush):
        api.return_value = self.issue
        authorize.return_value = self.request
        prepare.side_effect = RuntimeError("sensitive")
        for _ in range(2):
            self.assertFalse(executor.handle(42, "fixture", b"x"*32, 40))
        prepare.assert_called_once_with(executor.FINANCE, self.request, state_db=self.db)
        self.assertNotIn("sensitive", pending(self.db)[0][3])
        authorize.assert_called_once()

    def test_unit_boundaries(self):
        unit = Path("deploy/urbita-cd.service").read_text()
        self.assertIn("User=urbita-cd", unit)
        self.assertNotIn("SupplementaryGroups=docker", unit)
        self.assertNotIn("agent.env", unit)
        self.assertIn("ProtectSystem=strict", unit)
        self.assertIn("SocketMode=0660", Path("deploy/urbita-cd-executor.socket").read_text())
