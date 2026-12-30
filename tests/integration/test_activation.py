import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from agent.activation import activate
from agent.rollback import rollback
from agent.local_executor import inspect_compose

@unittest.skipUnless(os.environ.get("CD_DOCKER_ACTIVATION_TEST") == "1", "Dedicated CI runner only")
class ActivationIntegration(unittest.TestCase):
    def test_activation_and_rollback(self):
        # Real Docker images, synthetic application; only reference validation
        # and application-specific readiness are substituted.
        old = "cd-fixture:old"
        new = "cd-fixture:new"
        import re
        reference = re.compile(r"cd-fixture:(old|new)")
        def run(*args):
            return subprocess.check_output(["docker",*args],text=True).strip()
        self.assertFalse(run("ps","-aq","--filter","label=com.docker.compose.project=urbita-finance"))
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory/".env").write_text("")
            (directory/"compose.yaml").write_text(json.dumps({"services":{
                s:{"image":old,"profiles":["prepared"],"command":["sleep","600"]}
                for s in ("finance","importer")}}))
            compose = ["compose","--project-name","urbita-finance","--profile","prepared","-f",str(directory/"compose.yaml")]
            try:
                import pwd
                clean_env = {"PATH":"/usr/bin:/bin","HOME":pwd.getpwuid(os.geteuid()).pw_dir}
                subprocess.run(["/usr/bin/docker","compose","version"],env=clean_env,check=True)
                subprocess.run(["/usr/bin/docker",*compose,"config","--quiet"],env=clean_env,cwd=directory,check=True)
                for tag in (old,new):
                    subprocess.run(["docker","build","-t",tag,"-"],input=("FROM alpine:3.22\nLABEL fixture="+tag+"\n").encode(),check=True)
                old_id = run("image","inspect","--format","{{.Id}}",old)
                new_id = run("image","inspect","--format","{{.Id}}",new)
                run(*compose,"up","-d","--pull","never")
                with patch("agent.activation.REFERENCE",reference), patch("agent.local_executor.REFERENCE",reference), patch("agent.rollback.REFERENCE",reference), patch("agent.rollback.check",return_value={"fixture_ready":True}):
                    activate(directory,new,new_id,approved_image=new)
                    self.assertEqual(inspect_compose(directory)["images"],{"finance":new,"importer":new})
                    for service in ("finance","importer"):
                        self.assertEqual(run("inspect","--format","{{.Image}}",run(*compose,"ps","-q",service)),new_id)
                    rollback(directory,old,old_id,database_revision=["rev"],compatible_revision=["rev"])
                    self.assertEqual(inspect_compose(directory)["images"],{"finance":old,"importer":old})
                    for service in ("finance","importer"):
                        self.assertEqual(run("inspect","--format","{{.Image}}",run(*compose,"ps","-q",service)),old_id)
            finally:
                run(*compose,"down","--volumes","--remove-orphans")
