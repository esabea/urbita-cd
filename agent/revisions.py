"""Read-only schema revision probe for the local deployment pilot."""
from agent.database_targets import FINANCE
import json
import re
import subprocess
from agent.deployment import REFERENCE

HEADS = "import json; from alembic.config import Config; from alembic.script import ScriptDirectory; print(json.dumps(ScriptDirectory.from_config(Config('/opt/urbita-finance/alembic.ini')).get_heads()))"
CURRENT = f"SELECT coalesce(json_agg(version_num), '[]'::json) FROM {FINANCE.schema}.alembic_version"

def probe(directory, deployment, staged):
    def run(args):
        result = subprocess.run(["docker", *args], 
                                capture_output=True, text=True, timeout=60, check=False)
        if result.returncode:
            raise RuntimeError("Alembic revision probe failed")
        return result.stdout.strip()
    def revisions(args):
        data = json.loads(run(args))
        if not isinstance(data,list) or len(data)!=1 or not isinstance(data[0],str) or not re.fullmatch(r"[A-Za-z0-9_]{1,128}",data[0]):
            raise ValueError("Exactly one valid Alembic revision required")
        return data
    heads = []
    for ref, image_id in ((deployment["previous_image"], deployment["previous_image_id"]),
                          (deployment["candidate_image"], staged["candidate_image_id"])):
        if not REFERENCE.fullmatch(ref) or not re.fullmatch(r"sha256:[a-f0-9]{64}",image_id):
            raise ValueError("Invalid image identity")
        if run(["image","inspect","--format","{{.Id}}",ref]) != image_id:
            raise RuntimeError("Image identity changed")
        heads.append(revisions(["run","--rm","--pull","never","--network","none",
                                "--read-only","--cap-drop","ALL","--entrypoint","python",
                                image_id,"-c",HEADS]))
    # Query the verified database independently of Finance container availability.
    current = revisions(["exec", FINANCE.container, "psql", "-X",
                         "--no-password", "-U", FINANCE.user, "-d", FINANCE.database,
                         "-At", "-v", "ON_ERROR_STOP=1", "-c", CURRENT])
    return current, heads[0], heads[1]
