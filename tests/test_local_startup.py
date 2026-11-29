"""Exercise launcher + startup hydration in isolated child processes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import pytest
from harness import local_keyring as lk

ROOT = Path(__file__).resolve().parents[1]


def inspect_startup(root):
    code = '''
import importlib.util, json, sys
from pathlib import Path
from harness import local_keyring as lk
spec = importlib.util.spec_from_file_location('body_launch_under_test', 'packaging/common/body_launch.py')
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)
root = Path(sys.argv[1])
env = {'ANTHROPIC_API_KEY': 'inherited-not-authorized', 'AGENT_PROVIDER': 'anthropic'}
managed = lk.hydrate_startup(root / '.env', env)
print(json.dumps({'first_run': launcher.is_first_run(root), 'managed': managed,
                  'provider': env.get('AGENT_PROVIDER'), 'key_present': 'ANTHROPIC_API_KEY' in env}))
'''
    result = subprocess.run([sys.executable, '-c', code, str(root)], cwd=ROOT,
                            capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def test_fresh_directory(tmp_path):
    assert inspect_startup(tmp_path)['first_run']


@pytest.mark.parametrize('provider,rec', [
    ('openai', {'key': 'synthetic', 'model': 'test-model'}),
    ('local', {'base_url': 'http://localhost:11434/v1', 'model': 'test-model'}),
])
def test_configured_local_install_survives_new_process(tmp_path, provider, rec):
    ring = {provider: rec, '_active': provider}
    lk.save(tmp_path / '.env', ring)
    lk.write_config(tmp_path / '.env', ring)
    state = inspect_startup(tmp_path)
    assert state == {'first_run': False, 'managed': True, 'provider': provider, 'key_present': False}


@pytest.mark.parametrize('damage', ['removed-provider', 'missing-secret', 'corrupt-ring'])
def test_unready_local_install_never_uses_inherited_key(tmp_path, damage):
    ring = {'openai': {'key': 'synthetic'}, '_active': 'openai'}
    lk.save(tmp_path / '.env', ring)
    lk.write_config(tmp_path / '.env', ring)
    if damage == 'removed-provider':
        lk.save(tmp_path / '.env', {})
    elif damage == 'missing-secret':
        (tmp_path / lk.SECRET_NAME).unlink()
    else:
        (tmp_path / lk.RING_NAME).write_bytes(b'corrupt')
    # Even a stale plaintext marker must not override local ring readiness.
    with (tmp_path / '.env').open('a') as f:
        f.write('ANTHROPIC_API_KEY=sk-stale\n')
    state = inspect_startup(tmp_path)
    assert state == {'first_run': True, 'managed': True, 'provider': 'unconfigured', 'key_present': False}


def test_unmanaged_first_run_recognizes_all_providers(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location('body_launch_under_test', 'packaging/common/body_launch.py')
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)

    # Empty env is first run
    assert launcher.is_first_run(tmp_path) is True

    # OpenAI configured
    (tmp_path / '.env').write_text('OPENAI_API_KEY=sk-test-key-long-enough\n')
    assert launcher.is_first_run(tmp_path) is False

    # Gemini configured
    (tmp_path / '.env').write_text('GEMINI_API_KEY=AIzaSySyntheticKey\n')
    assert launcher.is_first_run(tmp_path) is False

    # Local Ollama configured
    (tmp_path / '.env').write_text('AGENT_PROVIDER=local\nOPENAI_BASE_URL=http://localhost:11434/v1\n')
    assert launcher.is_first_run(tmp_path) is False

    # Aedelgard key configured
    (tmp_path / '.env').write_text('AEDELGARD_AEDK=aedk_synthetic_key\n')
    assert launcher.is_first_run(tmp_path) is False
