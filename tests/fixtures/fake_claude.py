"""
CLI falso com o contrato do Claude Code que o app usa: lê --settings, dispara os hooks http
SessionStart/Stop (e PermissionRequest quando o prompt traz PEDIR:x), chama o statusLine e escreve na TUI. Roda dentro de um ConPTY real nos testes.

O "trabalho" é ecoar o prompt. Se o prompt (ou o task.md apontado) contiver FALHE, sai com código 3
sem disparar Stop.
"""

import json
import re
import subprocess
import sys
import os
import time
import urllib.request
from pathlib import Path


def post(hook: dict, payload: dict) -> dict:
    req = urllib.request.Request(
        hook["url"], data=json.dumps(payload).encode(), method="POST",
        headers={**hook.get("headers", {}), "Content-Type": "application/json"},
    )
    body = urllib.request.urlopen(req, timeout=10).read()
    return json.loads(body) if body.strip() else {}


def main() -> int:
    args = sys.argv[1:]
    settings_path = args[args.index("--settings") + 1]
    settings = json.loads(Path(settings_path).read_text(encoding="utf-8"))
    hooks = {k: v[0]["hooks"][0] for k, v in settings["hooks"].items()}
    positional = [a for i, a in enumerate(args) if not a.startswith("--")
                  and (i == 0 or args[i - 1] not in ("--settings", "--model", "--permission-mode", "--resume"))]
    prompt = positional[-1] if positional else ""
    for a in args:
        if a.startswith("--append-system-prompt-file=") and ("instrucoes de sistema" in prompt or not prompt):
            prompt = Path(a.split("=", 1)[1]).read_text(encoding="utf-8")
    match = re.search(r"arquivo (\S+task\.md)", prompt)
    if match:
        prompt = Path(match.group(1)).read_text(encoding="utf-8")

    session = "sess-" + Path(settings_path).parent.name
    print("\x1b[1mfake-claude\x1b[0m pronto", flush=True)
    post(hooks["SessionStart"], {"session_id": session, "hook_event_name": "SessionStart"})

    status_cmd = settings["statusLine"]["command"]
    subprocess.run(status_cmd, input=json.dumps({
        "session_id": session, "model": {"display_name": "Fake 1"},
        "cost": {"total_cost_usd": 0.25}, "context_window": {"used_percentage": 12},
        "rate_limits": {"five_hour": {"used_percentage": 40, "resets_at": 1}},
    }).encode(), shell=True, capture_output=True, timeout=30)

    if not prompt:
        time.sleep(float(os.environ.get("FAKE_CLAUDE_LINGER", "30")))
        return 0
    print(f"trabalhando em: {prompt[:200]!r}", flush=True)
    if "FALHE" in prompt:
        return 3
    time.sleep(0.3)
    post(hooks["UserPromptSubmit"], {"session_id": session})
    name = (re.search(r"TAREFA:(\w+)", prompt) or re.search(r"(.*)", prompt)).group(1)
    seen = ",".join(re.findall(r"FEITO:(\w+)", prompt))
    perm = ""
    asked = re.search(r"PEDIR:(\w+)", prompt)
    if asked and "PermissionRequest" in hooks:
        # Como o Claude Code ao ir mostrar o diálogo de permissão: pergunta ao hook e obedece à decisão.
        reply = post(hooks["PermissionRequest"], {
            "session_id": session, "hook_event_name": "PermissionRequest", "tool_name": "Bash",
            "tool_input": {"command": f"pip install {asked.group(1)}"}})
        decision = (reply.get("hookSpecificOutput") or {}).get("decision") or {}
        perm = f" perm={decision.get('behavior', 'ask')}"
    post(hooks["Stop"], {"session_id": session, "last_assistant_message": f"FEITO:{name} deps=[{seen}]{perm}"})
    time.sleep(float(os.environ.get("FAKE_CLAUDE_LINGER", "30")))  # CLI interativo continua aberto após o turno
    return 0


if __name__ == "__main__":
    sys.exit(main())
