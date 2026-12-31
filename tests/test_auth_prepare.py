import unittest
from pathlib import Path
from unittest.mock import patch
from agent.auth_prepare import prepare_auth


class AuthPrepareTests(unittest.TestCase):
    def setUp(self):
        self.request = dict(service='urbita-auth', image='candidate', run_id=1, attempt=1)
        self.deployment = dict(previous_image='old', previous_image_id='old-id')
        self.staged = dict(previous_image_id='old-id', candidate_image_id='new-id', rollback_tag='tag')
        self.fixture = dict(project='urbita-auth', network='test', env_file='/fixture/env', secrets_directory='/fixture/keys')
        for name, result in [('plan_auth', self.deployment), ('isolated_network_id', 'network-id'), ('verify_available', None), ('stage', self.staged), ('compare_images', {'schema_readable': True})]:
            p = patch('agent.auth_prepare.' + name, return_value=result)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)

    def execute(self):
        return prepare_auth(Path('/fixture'), self.request, **self.fixture)

    def test_success(self):
        result = self.execute()
        self.assertEqual(result['status'], 'fixture_validated')
        self.assertFalse(result['activation_enabled'])
        self.stage.assert_called_once_with('old', 'candidate', 'old-id', 1, 1, service='urbita-auth')
        self.assertEqual(self.plan_auth.call_count, 2)

    def test_wrong_service(self):
        self.request['service'] = 'urbita-finance'
        with self.assertRaises(ValueError):
            self.execute()
        self.plan_auth.assert_not_called()

    def test_registry_failure(self):
        self.verify_available.side_effect = RuntimeError('unavailable')
        with self.assertRaises(RuntimeError):
            self.execute()
        self.stage.assert_not_called()

    def test_probe_failure(self):
        self.compare_images.side_effect = RuntimeError('incompatible')
        with self.assertRaises(RuntimeError):
            self.execute()

    def test_deployment_changed(self):
        self.plan_auth.side_effect = [self.deployment, {}]
        with self.assertRaisesRegex(RuntimeError, 'deployment changed'):
            self.execute()

    def test_network_changed(self):
        self.isolated_network_id.side_effect = ['first', 'second']
        with self.assertRaisesRegex(RuntimeError, 'network changed'):
            self.execute()
        self.compare_images.assert_not_called()
