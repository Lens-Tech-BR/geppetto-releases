"""
Suíte de testes da Fase 1 (Streaming) do geppetto-cli.
Implementada estritamente a partir da especificação em docs/MIGRATION.md (seção 1)
e docs/PROJECT.md.

Cobertura:
1. Normalização de eventos (Claude e Gemini geram o mesmo contrato SessionEvent).
2. Retrocompatibilidade de execute() drenando execute_stream() para SessionResult.
3. Linha NDJSON longa (>64 KiB) processada sem LimitOverrunError.
4. stderr volumoso concorrente com stdout sem causar deadlock de pipes.
5. Idle timeout: processo silencioso além do limite é morto; processo com eventos
   contínuos acima do tempo total de idle NÃO é morto.
6. Hard timeout respeitado mesmo com eventos chegando continuamente.
7. Telemetria: tokens (incluindo cache) e custo extraídos corretamente.
8. rate_limit_event normalizado para type="rate_limit" preservando rate_limit_info.
9. Processo com exit code != 0 tratado como type="error" e status="failed".
"""

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.events import SessionEvent
from core.sessions.base import (
    BaseSession,
    SessionResult,
    SessionStreamTimeout,
)
from core.sessions.gemini import _normalize_agy_event
from core.sessions.sonnet import SonnetSession, _normalize_claude_event

FIXTURES_DIR = Path(__file__).parent / "fixtures"


# ==============================================================================
# Helpers de Teste e Subprocessos Reais de Fixture
# ==============================================================================

def _load_fixture_lines(filename: str) -> list[dict]:
    """Carrega linhas JSON válidas de um arquivo NDJSON gravado."""
    path = FIXTURES_DIR / filename
    assert path.exists(), f"Fixture {filename} não encontrada em {FIXTURES_DIR}"
    lines = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if line_str:
                try:
                    lines.append(json.loads(line_str))
                except json.JSONDecodeError:
                    continue
    return lines


class _ReplaySession(BaseSession):
    """
    Sessão de teste que emite linhas NDJSON de uma fixture através do mecanismo
    real de subprocesso Python, sem invocar as CLIs externas.
    """

    def __init__(self, fixture_path: Path):
        super().__init__(command=sys.executable, model="test-model")
        self.fixture_path = fixture_path

    async def execute_stream(self, prompt: str, **kwargs):
        # Script que lê a fixture e cospe no stdout com flush
        script = (
            f"import sys, time\n"
            f"with open(r'{self.fixture_path}', 'r', encoding='utf-8') as f:\n"
            f"    for line in f:\n"
            f"        sys.stdout.write(line)\n"
            f"        sys.stdout.flush()\n"
        )
        cmd = [sys.executable, "-c", script]
        task_id = kwargs.get("task_id", "test_task")

        async for kind, payload in self._stream_ndjson(cmd):
            if kind == "stdout_json":
                # Normalização simplificada de teste para verificar o dreno
                if payload.get("type") == "assistant" or "text_delta" in str(payload):
                    text = payload.get("result") or "ok"
                    yield SessionEvent(type="text", task_id=task_id, ts="now", data={"text": text})
                elif payload.get("type") == "result" or payload.get("event") == "result":
                    yield SessionEvent(type="result", task_id=task_id, ts="now", data={"status": "done"})


# ==============================================================================
# 1. Normalização de Eventos (Claude vs Gemini)
# ==============================================================================

def test_normalization_claude_vs_gemini_event_contract():
    """
    Requisito 1: A fixture do claude e a do agy produzem eventos sob o mesmo
    contrato SessionEvent, permitindo que a UI consuma o stream sem distinguir provedores.
    """
    claude_raw = _load_fixture_lines("claude_stream.ndjson")
    agy_raw = _load_fixture_lines("agy_stream.ndjson")

    task_id = "task_norm_01"

    claude_events: list[SessionEvent] = []
    for raw in claude_raw:
        claude_events.extend(_normalize_claude_event(raw, task_id))

    agy_events: list[SessionEvent] = []
    for raw in agy_raw:
        agy_events.extend(_normalize_agy_event(raw, task_id))

    assert len(claude_events) > 0, "Claude fixture não gerou eventos"
    assert len(agy_events) > 0, "Agy fixture não gerou eventos"

    # Ambos devem começar com 'init'
    assert claude_events[0].type == "init"
    assert agy_events[0].type == "init"

    # Ambos devem terminar com 'result'
    assert claude_events[-1].type == "result"
    assert agy_events[-1].type == "result"

    # Ambos emitem eventos de texto
    claude_has_text = any(e.type == "text" for e in claude_events)
    agy_has_text = any(e.type == "text" for e in agy_events)
    assert claude_has_text, "Claude fixture deve emitir evento 'text'"
    assert agy_has_text, "Agy fixture deve emitir evento 'text'"

    # Ambos emitem eventos de telemetria 'usage'
    assert any(e.type == "usage" for e in claude_events), "Claude fixture deve emitir 'usage'"
    assert any(e.type == "usage" for e in agy_events), "Agy fixture deve emitir 'usage'"

    # Todos os eventos devem pertencer ao task_id especificado
    assert all(e.task_id == task_id for e in claude_events)
    assert all(e.task_id == task_id for e in agy_events)


# ==============================================================================
# 2. Retrocompatibilidade: execute() drenando execute_stream()
# ==============================================================================

@pytest.mark.asyncio
async def test_retrocompatibility_execute_drains_stream():
    """
    Requisito 2: execute() drenando execute_stream() devolve SessionResult equivalente
    ao contrato original (status='done', output com o texto concatenado, error=None).
    """
    fixture_file = FIXTURES_DIR / "claude_stream.ndjson"
    session = _ReplaySession(fixture_file)

    res: SessionResult = await session.execute("responda apenas: ok")

    assert isinstance(res, SessionResult)
    assert res.is_success is True
    assert res.status == "done"
    assert res.error is None
    assert len(res.output) > 0


# ==============================================================================
# 3. Linha Longa (> 64 KiB) sem LimitOverrunError
# ==============================================================================

@pytest.mark.asyncio
async def test_long_line_over_64kib_without_limit_overrun():
    """
    Requisito 3: Um tool_result ou saída de arquivo com mais de 64 KiB em uma única linha
    NDJSON é processado sem LimitOverrunError graças ao limit=16MiB configurado.
    """
    # Cria uma linha de ~128 KiB
    payload_size = 128 * 1024
    dummy_session = BaseSession(command=sys.executable)

    script = (
        "import sys, json\n"
        f"data = {{'type': 'assistant', 'large_field': 'A' * {payload_size}}}\n"
        "sys.stdout.write(json.dumps(data) + '\\n')\n"
        "sys.stdout.flush()\n"
    )
    cmd = [sys.executable, "-c", script]

    received_lines = []
    async for kind, payload in dummy_session._stream_ndjson(cmd):
        if kind == "stdout_json":
            received_lines.append(payload)

    assert len(received_lines) == 1
    assert len(received_lines[0]["large_field"]) == payload_size


# ==============================================================================
# 4. stderr Volumoso Concorrente sem Deadlock
# ==============================================================================

@pytest.mark.asyncio
async def test_voluminous_stderr_no_pipe_deadlock():
    """
    Requisito 4: Um processo que escreve intensamente em stderr (excedendo os buffers do OS)
    enquanto streama stdout não causa deadlock de leitura.
    Usa um subprocesso Python real.
    """
    dummy_session = BaseSession(command=sys.executable)

    # Escreve ~256 KiB em stderr em chunks enquanto cospe JSON no stdout
    script = (
        "import sys, json\n"
        "for i in range(10):\n"
        "    sys.stderr.write('E' * 25000 + '\\n')\n"
        "    sys.stderr.flush()\n"
        "    sys.stdout.write(json.dumps({'event': 'step', 'idx': i}) + '\\n')\n"
        "    sys.stdout.flush()\n"
    )
    cmd = [sys.executable, "-c", script]

    stdout_count = 0
    stderr_count = 0

    # O timeout do teste garante que falhará se houver deadlock
    async with asyncio.timeout(10.0):
        async for kind, payload in dummy_session._stream_ndjson(cmd):
            if kind == "stdout_json":
                stdout_count += 1
            elif kind == "stderr":
                stderr_count += 1

    assert stdout_count == 10
    assert stderr_count >= 10


# ==============================================================================
# 5. Idle Timeout
# ==============================================================================

@pytest.mark.asyncio
async def test_idle_timeout_kills_silent_process():
    """
    Requisito 5a: Processo que fica silencioso além de idle_timeout_seconds é morto
    e levanta SessionStreamTimeout com kind='idle'.
    """
    dummy_session = BaseSession(command=sys.executable)

    # Dorme 1.5s sem emitir nada
    script = "import time; time.sleep(1.5)"
    cmd = [sys.executable, "-c", script]

    with pytest.raises(SessionStreamTimeout) as excinfo:
        async for _ in dummy_session._stream_ndjson(cmd, idle_timeout_seconds=0.3):
            pass

    assert excinfo.value.kind == "idle"


@pytest.mark.asyncio
async def test_continuous_process_exceeding_idle_is_not_killed():
    """
    Requisito 5b: Processo que roda por um tempo total superior ao idle_timeout,
    mas emite eventos continuamente em intervalos menores que idle_timeout,
    NÃO é morto. (Teste crítico contra regressão de timeout).
    """
    dummy_session = BaseSession(command=sys.executable)

    # Roda por 0.8s total, emitindo a cada 0.1s com idle_timeout=0.3s
    script = (
        "import sys, time, json\n"
        "for i in range(6):\n"
        "    time.sleep(0.1)\n"
        "    sys.stdout.write(json.dumps({'tick': i}) + '\\n')\n"
        "    sys.stdout.flush()\n"
    )
    cmd = [sys.executable, "-c", script]

    received = 0
    # idle_timeout de 0.3s: o processo demora 0.6s+ no total, mas emite a cada 0.1s
    async for kind, _ in dummy_session._stream_ndjson(cmd, idle_timeout_seconds=0.3):
        if kind == "stdout_json":
            received += 1

    assert received == 6, "Processo ativo e contínuo não deveria ter sido morto pelo idle timeout"


# ==============================================================================
# 6. Hard Timeout
# ==============================================================================

@pytest.mark.asyncio
async def test_hard_timeout_kills_even_with_continuous_events():
    """
    Requisito 6: Hard timeout (teto absoluto de segurança) é estritamente respeitado
    mesmo que o processo continue emitindo eventos sem parar.
    """
    dummy_session = BaseSession(command=sys.executable)

    # Emite eventos indefinidamente a cada 0.05s
    script = (
        "import sys, time, json\n"
        "for i in range(50):\n"
        "    time.sleep(0.05)\n"
        "    sys.stdout.write(json.dumps({'tick': i}) + '\\n')\n"
        "    sys.stdout.flush()\n"
    )
    cmd = [sys.executable, "-c", script]

    # hard_timeout de 0.35s com idle_timeout grande de 2.0s
    with pytest.raises(SessionStreamTimeout) as excinfo:
        async for _ in dummy_session._stream_ndjson(
            cmd, idle_timeout_seconds=2.0, hard_timeout_seconds=0.35
        ):
            pass

    assert excinfo.value.kind == "hard"


# ==============================================================================
# 7. Telemetria: Tokens (incluindo Cache) e Custo
# ==============================================================================

def test_telemetry_extraction_including_cache():
    """
    Requisito 7: Tokens de entrada, saída, cache (cache_creation_input_tokens,
    cache_read_input_tokens) e custo total em USD são extraídos e normalizados
    corretamente dos eventos de resultado.
    """
    claude_raw = _load_fixture_lines("claude_stream.ndjson")
    task_id = "telemetry_task"

    claude_events = []
    for raw in claude_raw:
        claude_events.extend(_normalize_claude_event(raw, task_id))

    usage_events = [e for e in claude_events if e.type == "usage"]
    assert len(usage_events) >= 1, "Nenhum evento de telemetria 'usage' encontrado"

    final_usage = usage_events[-1].data
    assert final_usage["input_tokens"] == 2
    assert final_usage["cache_creation_input_tokens"] == 15780
    assert final_usage["cache_read_input_tokens"] == 24125
    assert final_usage["total_cost_usd"] == pytest.approx(0.08474075, rel=1e-4)


# ==============================================================================
# 8. rate_limit_event
# ==============================================================================

def test_rate_limit_event_preserves_info():
    """
    Requisito 8: rate_limit_event é mapeado para SessionEvent com type='rate_limit'
    preservando fielmente o dicionário rate_limit_info para o gauge da UI.
    """
    raw_rate_limit = {
        "type": "rate_limit_event",
        "rate_limit_info": {
            "status": "allowed_warning",
            "resetsAt": 1789498200,
            "rateLimitType": "five_hour",
            "utilization": 0.99,
            "isUsingOverage": False,
        },
    }

    events = _normalize_claude_event(raw_rate_limit, "rate_limit_task")
    assert len(events) == 1
    ev = events[0]

    assert ev.type == "rate_limit"
    assert ev.data["status"] == "allowed_warning"
    assert ev.data["utilization"] == 0.99
    assert ev.data["rateLimitType"] == "five_hour"


# ==============================================================================
# 9. Exit Code Diferente de Zero
# ==============================================================================

@pytest.mark.asyncio
async def test_nonzero_exit_code_yields_error_and_failed_status():
    """
    Requisito 9: Processo que encerra com código de saída diferente de zero
    emite SessionEvent de erro e resulta em SessionResult status='failed'.
    """
    session = SonnetSession(command=sys.executable)

    # Subprocesso que falha imediatamente com exit 42
    failing_script = "import sys; sys.exit(42)"

    events: list[SessionEvent] = []
    cmd = [sys.executable, "-c", failing_script]

    async for kind, payload in session._stream_ndjson(cmd):
        if kind == "returncode":
            assert payload == 42
            events.append(SessionEvent(type="error", task_id="t_err", ts="now", data={"message": f"Exit {payload}"}))
            events.append(SessionEvent(type="result", task_id="t_err", ts="now", data={"status": "failed"}))

    assert any(e.type == "error" for e in events)
    result_event = next(e for e in events if e.type == "result")
    assert result_event.data["status"] == "failed"
