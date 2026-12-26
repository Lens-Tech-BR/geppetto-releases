import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import yaml

import daemon
from core import planner
from core.scheduler import Scheduler


def test_model_settings_roundtrip(tmp_path, monkeypatch):
    original = Path('config.yaml').read_text(encoding='utf-8')
    path = tmp_path / 'config.yaml'
    catalog_path = tmp_path / 'models.json'
    path.write_text(original, encoding='utf-8')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(daemon, 'get_daemon_token', lambda: 'test-token')
    monkeypatch.setattr(daemon, 'model_catalog_path', lambda: catalog_path)
    client = TestClient(daemon.app)
    headers = {'Authorization': 'Bearer test-token'}
    assert client.get('/settings/models').status_code == 401
    assert client.get('/settings/model-catalog').status_code == 401
    models = client.get('/settings/models', headers=headers).json()
    presets = client.get('/settings/model-catalog', headers=headers).json()
    assert {'cli': 'agy', 'model': 'gemini-4-neon-medium', 'adapter': 'agy'} in presets
    assert {'cli': 'claude', 'model': 'sonnet', 'adapter': 'claude'} in presets
    assert {'cli': 'agy', 'model': 'gemini-4-hydrogen-medium', 'adapter': 'agy'} in presets
    assert client.put('/settings/models', json=models).status_code == 401
    models['orchestrator'] = {'cli': 'minha-cli', 'model': 'modelo livre @latest', 'adapter': 'agy'}
    models['executor'] = {'cli': 'outra-cli', 'model': 'executor-custom', 'adapter': 'agy'}
    assert client.put('/settings/models', headers=headers, json=models).status_code == 200
    assert client.get('/settings/models', headers=headers).json() == models
    saved_catalog = client.get('/settings/model-catalog', headers=headers).json()
    assert models['orchestrator'] in saved_catalog
    assert models['executor'] in saved_catalog
    assert json.loads(catalog_path.read_text(encoding='utf-8')) == saved_catalog
    saved = path.read_text(encoding='utf-8')
    assert saved[saved.index('# Parâmetros'):] == original[original.index('# Parâmetros'):]
    cfg = yaml.safe_load(saved)
    assert cfg['execution'] == yaml.safe_load(original)['execution']
    scheduler = Scheduler('test', tmp_path / 'state.sqlite', cfg)
    session = scheduler._create_session('sonnet')
    assert session.command == 'outra-cli'
    assert session.model == 'executor-custom'
    assert session.__class__.__name__ == 'GeminiSession'
    for bad in ('', '   ', 'bad\nmodel'):
        invalid = {**models, 'orchestrator': {'cli': 'agy', 'model': bad, 'adapter': 'agy'}}
        assert client.put('/settings/models', headers=headers, json=invalid).status_code == 422
    invalid = {**models, 'executor': {'cli': 'qualquer', 'model': 'modelo', 'adapter': 'desconhecido'}}
    assert client.put('/settings/models', headers=headers, json=invalid).status_code == 422
    assert path.read_text(encoding='utf-8') == saved
    monkeypatch.setattr(daemon.os, 'replace', lambda *args: (_ for _ in ()).throw(OSError('read only')))
    assert client.put('/settings/models', headers=headers, json=models).status_code == 500
    assert path.read_text(encoding='utf-8') == saved


def test_planner_uses_explicit_command(monkeypatch):
    process = AsyncMock()
    process.returncode = 0
    process.communicate.return_value = (json.dumps({'response': 'ok', 'tasks': []}).encode(), b'')
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr(planner.asyncio, 'create_subprocess_exec', spawn)
    monkeypatch.setattr(planner.shutil, 'which', lambda command: command)
    asyncio.run(planner.generate_plan([], command='custom-agy', model='default'))
    assert spawn.call_args.args[0] == 'custom-agy'
    assert '--model' not in spawn.call_args.args
    asyncio.run(planner.generate_plan([], command='custom-claude', model='gemini-custom'))
    assert spawn.call_args.args[0] == 'custom-claude'
    assert spawn.call_args.args[-2:] == ('--model', 'gemini-custom')
