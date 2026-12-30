"""Auth preparation against an explicitly supplied isolated fixture.

Not wired to the queue or production activation.
"""
from agent.auth_planning import plan_auth
from agent.auth_prepare_state import persist_preparation
from agent.auth_probe import compare_images, isolated_network_id
from agent.registry import verify_available
from agent.staging import prepare as stage


def prepare_auth(directory, request, *, project, network, env_file, secrets_directory, state_db=None):
    if request.get('service') != 'urbita-auth':
        raise ValueError('Auth request required')
    image = request['image']
    deployment = plan_auth(directory, image, project=project)
    network_id = isolated_network_id(network)
    verify_available(image, service='urbita-auth')
    staged = stage(deployment['previous_image'], image,
                   deployment['previous_image_id'], request['run_id'],
                   request['attempt'], service='urbita-auth')
    if isolated_network_id(network) != network_id:
        raise RuntimeError('Auth fixture network changed')
    compatibility = compare_images(staged['previous_image_id'], staged['candidate_image_id'],
                                   network=network, env_file=env_file,
                                   secrets_directory=secrets_directory)
    if plan_auth(directory, image, project=project) != deployment:
        raise RuntimeError('Auth deployment changed during preparation')
    if isolated_network_id(network) != network_id:
        raise RuntimeError('Auth fixture network changed')
    result = {'service': 'urbita-auth', 'status': 'fixture_validated',
            'run_id': request['run_id'], 'attempt': request['attempt'],
            'deployment': deployment, 'staged': staged,
            'compatibility': compatibility, 'activation_enabled': False}

    if state_db is not None:
        persist_preparation(state_db, result)
    return result
