import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from agent.backup import backup
from agent.restore import restore
from agent.database_targets import DatabaseTarget

@unittest.skipUnless(os.environ.get("CD_INTEGRATION_TEST") == "1", "CI-only Docker integration")
class PostgresIntegration(unittest.TestCase):
    def test_backup_restore(self):
        target = DatabaseTarget("cd-ci-postgres", "urbita", "finance", "services_admin")
        sql = """
CREATE SCHEMA finance;
CREATE TABLE public.users (id uuid PRIMARY KEY);
INSERT INTO public.users VALUES ('00000000-0000-0000-0000-000000000001');
CREATE TABLE finance.alembic_version (version_num text PRIMARY KEY);
INSERT INTO finance.alembic_version VALUES ('0002_seo_finance');
CREATE TABLE finance.finance_connections (owner_id uuid REFERENCES public.users(id));
CREATE TABLE finance.finance_accounts (owner_id uuid REFERENCES public.users(id));
CREATE TABLE finance.finance_source_state (owner_id uuid REFERENCES public.users(id));
CREATE TABLE finance.finance_transactions (id integer PRIMARY KEY);
INSERT INTO finance.finance_connections SELECT id FROM public.users;
INSERT INTO finance.finance_accounts SELECT id FROM public.users;
INSERT INTO finance.finance_source_state SELECT id FROM public.users;
INSERT INTO finance.finance_transactions VALUES (1);
"""
        subprocess.run(["docker","exec","-i",target.container,"psql","-X","-v","ON_ERROR_STOP=1","-U",target.user,"-d",target.database],input=sql.encode(),check=True)
        with tempfile.TemporaryDirectory() as tmp, patch("agent.backup.FINANCE",target), patch("agent.restore.FINANCE",target):
            archive = backup(Path(tmp),"finance","urbita",1,1)
            self.assertTrue(archive["archive_checked"])
            self.assertTrue(restore(archive,"0002_seo_finance"))
            with self.assertRaises(RuntimeError):
                restore(archive,"wrong_revision")
            with Path(archive["path"]).open("ab") as stream:
                stream.write(b"corruption")
            with self.assertRaisesRegex(RuntimeError,"checksum"):
                restore(archive,"0002_seo_finance")
        remaining = subprocess.check_output(["docker","ps","-aq","--filter","name=urbita-cd-restore-"])
        self.assertFalse(remaining.strip())
