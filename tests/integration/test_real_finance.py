import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from agent.activation import activate
from agent.rollback import rollback
from agent.health import check
from agent.deployment import REFERENCE
from agent.revisions import probe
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
                run("exec","cd-finance-db","psql","-U","services_admin","-d","urbita","-v","ON_ERROR_STOP=1","-c","CREATE SCHEMA finance; CREATE TABLE finance.alembic_version(version_num text); INSERT INTO finance.alembic_version VALUES ('0002_seo_finance');")
                run(*compose,"up","-d","--pull","never","--wait","--wait-timeout","180")
                check(directory,old,old_id,observation_seconds=1)
                with patch("agent.revisions.FINANCE",DatabaseTarget("cd-finance-db","urbita","finance","services_admin")):
                    current, previous, candidate = probe(directory,{"previous_image":old,"previous_image_id":old_id,"candidate_image":new},{"candidate_image_id":new_id})
                self.assertEqual(current,previous)
                self.assertEqual(current,candidate)
                activate(directory,new,new_id,approved_image=new)
                check(directory,new,new_id,observation_seconds=1)
                rollback(directory,old,old_id,database_revision=current,compatible_revision=previous)
                check(directory,old,old_id,observation_seconds=1)
            finally:
                try:
                    run(*compose,"down","--volumes","--remove-orphans")
                finally:
                    subprocess.run(["docker","rm","-fv","cd-finance-db"],check=False)
                    run("network","rm","cd-finance-isolated")
