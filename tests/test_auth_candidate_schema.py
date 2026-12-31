import json
import unittest
from unittest.mock import patch, Mock
from agent.auth_production_probe import candidate_schema_contract

class CandidateSchemaTests(unittest.TestCase):
    @patch("agent.auth_production_probe.subprocess.run")
    def test_offline_contract(self, run):
        run.return_value = Mock(returncode=0, stdout=json.dumps(["SELECT id FROM users LIMIT 0"]))
        result = candidate_schema_contract("sha256:"+"a"*64)
        self.assertEqual(result["query_count"], 1)
        args = run.call_args.args[0]
        self.assertEqual(args[args.index("--network")+1], "none")
        self.assertNotIn("--mount", args)
        self.assertNotIn("--env-file", args)

    @patch("agent.auth_production_probe.subprocess.run")
    def test_invalid_contract(self, run):
        run.return_value = Mock(returncode=0, stdout=json.dumps(["DELETE FROM users"]))
        with self.assertRaises(RuntimeError):
            candidate_schema_contract("sha256:"+"a"*64)
