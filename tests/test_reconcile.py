import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import ExitStack
from agent.reconcile import reconcile

OLD = "ghcr.io/esabea/urbita-finance@sha256:" + "a"*64
NEW = "ghcr.io/esabea/urbita-finance@sha256:" + "b"*64
OID = "sha256:" + "c"*64
NID = "sha256:" + "d"*64

class ReconcileTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.directory = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.journal = self.directory / "journal.db"
        details = dict(previous_image=OLD, previous_image_id=OID, candidate_image=NEW,
                       candidate_image_id=NID, revision=["rev"], backup={"restore_tested":True})
        with sqlite3.connect(self.journal) as db:
            db.execute("CREATE TABLE deployments (run_id INTEGER, attempt INTEGER, phase TEXT, details TEXT)")
            db.execute("INSERT INTO deployments VALUES (1,1,'activating',?)",(json.dumps(details),))
        self.m = {n:stack.enter_context(patch("agent.reconcile."+n)) for n in ("plan","inspect_compose","probe","check")}
        self.release(NEW,NID)
        self.m["probe"].return_value = (["rev"],["rev"],["rev"])
        self.m["check"].return_value = {"api_ready":True}

    def release(self,image,image_id):
        self.m["plan"].return_value = dict(previous_image=image,previous_image_id=image_id)
        self.m["inspect_compose"].return_value = {"images":{"finance":image,"importer":image}}

    def run_reconcile(self):
        return reconcile(self.directory,self.journal,1,1)

    def state(self):
        with sqlite3.connect(self.journal) as db:
            return db.execute("SELECT phase FROM deployments").fetchone()[0]

    def test_candidate(self):
        self.assertEqual(self.run_reconcile(),"completed")
        self.assertEqual(self.state(),"completed")

    def test_previous(self):
        self.release(OLD,OID)
        self.assertEqual(self.run_reconcile(),"rolled_back")

    def test_mismatch(self):
        self.m["inspect_compose"].return_value = {"images":{"finance":OLD,"importer":OLD}}
        with self.assertRaises(RuntimeError): self.run_reconcile()
        self.assertEqual(self.state(),"activating")

    def test_health_failure(self):
        self.m["check"].side_effect = RuntimeError("unhealthy")
        with self.assertRaises(RuntimeError): self.run_reconcile()
        self.assertEqual(self.state(),"activating")

    def test_revision_mismatch(self):
        self.m["probe"].return_value = (["other"],["rev"],["rev"])
        with self.assertRaises((RuntimeError,ValueError)): self.run_reconcile()
        self.assertEqual(self.state(),"activating")

    def test_duplicate_journal_rows_fail_closed(self):
        with sqlite3.connect(self.journal) as db:
            db.execute("INSERT INTO deployments SELECT * FROM deployments")
        with self.assertRaisesRegex(RuntimeError, "phase conflict"):
            self.run_reconcile()
        self.assertEqual(self.state(), "activating")
