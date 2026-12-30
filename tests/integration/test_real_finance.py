import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
import sqlite3
from agent.orchestrator import execute
from agent.reconcile import reconcile
from agent.activation import activate
from agent.health import check
from agent.deployment import REFERENCE
from agent.database_targets import DatabaseTarget
from unittest.mock import patch

@unittest.skipUnless(os.environ.get("CD_REAL_FINANCE_TEST") == "1" and os.environ.get("GITHUB_ACTIONS") == "true", "Hosted integration only")
class RealFinanceIntegration(unittest.TestCase):
    def test_release_transition(self):
        old, new = (os.environ[k] for k in ("PREVIOUS_IMAGE","CANDIDATE_IMAGE"))
        self.assertTrue(REFERENCE.fullmatch(old) and REFERENCE.fullmatch(new))
        def run(*args, **kwargs):
            return subprocess.check_output(["docker",*args],text=True,timeout=300,**kwargs).strip()
        self.assertFalse(run("ps","-aq","--filter","label=com.docker.compose.project=urbita-finance"))
        old_id, new_id = (run("image","inspect","--format","{{.Id}}",i) for i in (old,new))
        self.assertNotEqual(old_id,new_id)
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory/".env").write_text("DATABASE_URL=postgresql+psycopg://services_admin:fixture@cd-finance-db/urbita\nFINANCE_AGENT_ENABLED=false\n")
            services = {s:{"image":old,"profiles":["prepared"],"env_file":".env","networks":["isolated"]} for s in ("finance","importer")}
            # Import worker is intentionally inert; no bank calls.
            services["importer"].update(command=["python","-c","import time; time.sleep(3600)"],healthcheck={"disable":True})
            (directory/"compose.yaml").write_text(json.dumps({"services":services,"networks":{"isolated":{"external":True,"name":"cd-finance-isolated"}}}))
            compose = ["compose","--project-name","urbita-finance","--profile","prepared","-f",str(directory/"compose.yaml")]
            run("network","create","--internal","cd-finance-isolated")
            try:
                run("run","-d","--name","cd-finance-db","--network","cd-finance-isolated","-e","POSTGRES_USER=services_admin","-e","POSTGRES_PASSWORD=fixture","-e","POSTGRES_DB=urbita","postgres:17")
                import time
                for _ in range(60):
                    try:
                        run("exec","cd-finance-db","pg_isready","-h","127.0.0.1","-U","services_admin")
                        break
                    except subprocess.CalledProcessError:
                        time.sleep(2)
                else:
                    self.fail("Database not ready")
                run("exec","cd-finance-db","psql","-U","services_admin","-d","urbita","-v","ON_ERROR_STOP=1","-c","\nCREATE SCHEMA finance;\nCREATE TABLE public.users (id uuid PRIMARY KEY);\nINSERT INTO public.users VALUES ('00000000-0000-0000-0000-000000000001');\nCREATE TABLE finance.alembic_version (version_num text PRIMARY KEY);\nINSERT INTO finance.alembic_version VALUES ('0002_seo_finance');\nCREATE TABLE finance.finance_connections (owner_id uuid REFERENCES public.users(id));\nCREATE TABLE finance.finance_accounts (owner_id uuid REFERENCES public.users(id));\nCREATE TABLE finance.finance_source_state (owner_id uuid REFERENCES public.users(id));\nCREATE TABLE finance.finance_transactions (id integer PRIMARY KEY);\nINSERT INTO finance.finance_connections SELECT id FROM public.users;\nINSERT INTO finance.finance_accounts SELECT id FROM public.users;\nINSERT INTO finance.finance_source_state SELECT id FROM public.users;\nINSERT INTO finance.finance_transactions VALUES (1);\n")
                run(*compose,"up","-d","--pull","never","--wait","--wait-timeout","180")
                check(directory,old,old_id,observation_seconds=1)
                target = DatabaseTarget("cd-finance-db","urbita","finance","services_admin")
                journal = directory / "journal.db"
                backups = directory / "backups"
                backups.mkdir(mode=0o700)
                def deploy(image, run_id):
                    return execute(directory,image,run_id,1,journal=journal,approved_image=image,
                                   backup_directory=backups,pg_service="finance",pg_database="urbita")
                def state(run_id):
                    with sqlite3.connect(journal) as db:
                        phase, details = db.execute("SELECT phase,details FROM deployments WHERE run_id=?", (run_id,)).fetchone()
                    self.assertTrue(json.loads(details)["backup"]["restore_tested"])
                    return phase
                with patch("agent.revisions.FINANCE",target), patch("agent.backup.FINANCE",target), patch("agent.restore.FINANCE",target):
                    self.assertEqual(deploy(new,1),"completed")
                    self.assertEqual(state(1),"completed")
                    check(directory,new,new_id,observation_seconds=1)
                    # Inject a failure after real activation; rollback itself is real.
                    with patch("agent.orchestrator.check",side_effect=RuntimeError("Injected readiness failure")):
                        self.assertEqual(deploy(old,2),"rolled_back")
                    self.assertEqual(state(2),"rolled_back")
                    check(directory,new,new_id,observation_seconds=1)
                    # Interrupt after real activation, before journal completion.
                    def interrupted(*args, **kwargs):
                        activate(*args, **kwargs)
                        raise KeyboardInterrupt
                    with patch("agent.orchestrator.activate",side_effect=interrupted):
                        with self.assertRaises(KeyboardInterrupt):
                            deploy(old,3)
                    self.assertEqual(state(3),"activating")
                    self.assertEqual(reconcile(directory,journal,3,1),"completed")
                    self.assertEqual(state(3),"completed")
                    check(directory,old,old_id,observation_seconds=1)
                self.assertEqual(len(list(backups.glob("*.dump"))),3)
                self.assertFalse(run("ps","-aq","--filter","name=urbita-cd-restore-"))
            finally:
                try:
                    run(*compose,"down","--volumes","--remove-orphans")
                finally:
                    subprocess.run(["docker","rm","-fv","cd-finance-db"],check=False)
                    run("network","rm","cd-finance-isolated")
