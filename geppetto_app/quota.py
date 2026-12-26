"""
Leitura inteligente de cota (usage / rate limits) por executor. Só biblioteca padrão.

O número cru de "% usado" engana: 72% de uma janela de 5 h que renova em 10 minutos não é problema, e 40%
gastos na primeira hora de uma janela semanal é. Este módulo transforma as leituras de cota que o app já
guarda em um veredito por executor, que o orquestrador lê em `list_executors` (campo `quota`) e que
`catalog.ranking` usa para poupar quem está acabando:

- `assess_window`: avalia UMA janela (5 h, diária, semanal, mensal) olhando o uso, o tempo que falta para
  renovar e o ritmo de consumo (`pace` > 1 = gastando mais rápido que o ritmo uniforme da janela). Janela cujo
  `resets_at` já passou renovou desde a leitura: nunca penaliza.
- `executor_quota`: escolhe, para um executor (cli + modelo), as janelas que valem para ele (statusLine do
  Claude, grupos de modelos do agy, 5 h/semanal do Codex, mensal do Cursor) e devolve a mais crítica.
- `next_refresh_delay`: quando reler a cota (logo após uma janela renovar; mais cedo sob pressão).

Status: `ok` < `warning` < `critical` < `exhausted` (`unknown` = leitura sem percentual).
"""

from __future__ import annotations

import math
import re
import time
from datetime import datetime
from typing import Any

# Duração padrão de cada tipo de janela, em segundos.
WINDOW_SECONDS: dict[str, int] = {
    "5h": 5 * 3600,
    "daily": 24 * 3600,
    "weekly": 7 * 24 * 3600,
    "monthly": 30 * 24 * 3600,
}
WINDOW_LABELS = {"5h": "5 h", "daily": "diária", "weekly": "semanal", "monthly": "mensal"}
WINDOW_LABELS_EN = {"5h": "5 h", "daily": "daily", "weekly": "weekly", "monthly": "monthly"}

SEVERITY: dict[str, int] = {"unknown": -1, "ok": 0, "warning": 1, "critical": 2, "exhausted": 3}

_KIND_ALIASES = {
    "5h": "5h", "five_hour": "5h", "five-hour": "5h", "fivehour": "5h", "5_hour": "5h", "5-hour": "5h",
    "daily": "daily", "day": "daily", "24h": "daily", "1d": "daily",
    "weekly": "weekly", "week": "weekly", "seven_day": "weekly", "seven-day": "weekly", "sevenday": "weekly",
    "7d": "weekly",
    "monthly": "monthly", "month": "monthly", "spend_limit": "monthly", "30d": "monthly",
}

# Limites de decisão (ver assess_window).
EXHAUSTED_PCT = 95.0  # acima disto, esgotada mesmo renovando logo
EXHAUSTED_SOFT_PCT, EXHAUSTED_SOFT_RESET_S = 90.0, 1800  # ≥ 90% e falta mais de 30 min
CRITICAL_PCT, CRITICAL_RESET_S = 85.0, 900  # ≥ 85% e falta mais de 15 min
CRITICAL_EARLY_PCT, CRITICAL_EARLY_ELAPSED = 75.0, 0.50  # ≥ 75% antes de metade da janela
WARNING_PCT, WARNING_LATE_ELAPSED = 70.0, 0.85  # ≥ 70%, salvo janela quase no fim com uso < 90%
WARNING_PACE_PCT, WARNING_PACE_ELAPSED, WARNING_PROJECTED_PCT = 55.0, 0.30, 115.0
MIN_ELAPSED = 0.05  # piso do tempo decorrido ao calcular o ritmo (evita divisão por ~0 no início da janela)
ON_DEMAND_HEADROOM_PCT = 85.0  # Cursor: on-demand abaixo disto = ainda há folga depois do incluído


# ------------------------------------------------------------------------------------------- utilitários
def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _epoch(value: Any) -> float | None:
    """Segundos desde a época. Aceita número (segundos ou milissegundos), texto numérico ou ISO 8601."""
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        out = _num(text)
        if out is None:
            try:
                out = datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
            except ValueError:
                return None
    else:
        out = _num(value)
    if out is None or out <= 0:
        return None
    return out / 1000.0 if out > 1e11 else out  # milissegundos


def normalize_kind(kind: Any) -> str:
    """'five_hour' → '5h', 'seven_day' → 'weekly', 'monthly:included' → 'monthly', 'spend_limit' → 'monthly'."""
    head = str(kind or "").strip().lower().split(":", 1)[0]
    return _KIND_ALIASES.get(head, head)


def format_duration(seconds: float | None, lang: str = "pt-BR") -> str | None:
    """'3h40m', '45m', '2d4h', '<1m'; 'renovando' quando já passou. None sem dado."""
    if seconds is None:
        return None
    total = int(seconds)
    if total <= 0:
        return "renewing" if lang == "en" else "renovando"
    if total < 60:
        return "<1m"
    minutes = total // 60
    if minutes < 60:
        return f"{minutes}m"
    hours, rest = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h{rest}m" if rest else f"{hours}h"
    days, hours = divmod(hours, 24)
    return f"{days}d{hours}h" if hours else f"{days}d"


# ------------------------------------------------------------------------------------------- uma janela
def assess_window(kind: Any, used_percentage: Any, resets_at: Any = None, updated_at: Any = None,
                  now: float | None = None) -> dict[str, Any]:
    """
    Avalia uma janela de cota.

    - `resets_at` no passado: a janela renovou desde a leitura. `expired=True`, `status="ok"`,
      `remaining_pct=100.0` e `effective_used=0.0` (o `used_percentage` cru fica como veio): nunca pune
      um modelo já renovado.
    - Ativa: `remaining_pct`, `resets_in_s`, `elapsed_ratio` (fração da janela já decorrida, quando a duração
      é conhecida), `pace` (consumo ÷ tempo decorrido; > 1 = mais rápido que o ritmo uniforme) e
      `projected_pct` (uso projetado para o fim da janela no ritmo atual).
    - `status`: exhausted / critical / warning / ok, levando em conta quanto falta para renovar e o ritmo
      (72% usado quando a janela está no fim e renova logo é `ok`; 80% na primeira metade é `critical`).
    - Sem percentual válido: `status="unknown"`.
    """
    now = time.time() if now is None else float(now)
    kind = normalize_kind(kind)
    duration = WINDOW_SECONDS.get(kind)
    used = _num(used_percentage)
    reset = _epoch(resets_at)
    out: dict[str, Any] = {
        "kind": kind, "duration_s": duration, "used_percentage": used, "resets_at": reset,
        "updated_at": _epoch(updated_at), "status": "unknown", "remaining_pct": None, "effective_used": None,
        "resets_in_s": None, "elapsed_ratio": None, "pace": None, "projected_pct": None, "expired": False,
    }
    if used is None:
        return out
    if reset is not None and reset <= now:
        return {**out, "status": "ok", "expired": True, "remaining_pct": 100.0, "effective_used": 0.0,
                "resets_in_s": 0.0, "expired_for_s": round(now - reset, 1)}

    resets_in = None if reset is None else reset - now
    elapsed = None
    pace = projected = None
    if duration and resets_in is not None:
        elapsed = min(1.0, max(0.0, 1.0 - resets_in / duration))
        floor = max(elapsed, MIN_ELAPSED)
        pace = round((used / 100.0) / floor, 2)
        projected = round(used / floor, 1)

    far = resets_in is None  # sem hora de renovação: tratar como "longe"
    if used >= EXHAUSTED_PCT or (used >= EXHAUSTED_SOFT_PCT and (far or resets_in > EXHAUSTED_SOFT_RESET_S)):
        status = "exhausted"
    elif (used >= CRITICAL_PCT and (far or resets_in > CRITICAL_RESET_S)) or (
            used >= CRITICAL_EARLY_PCT and elapsed is not None and elapsed < CRITICAL_EARLY_ELAPSED):
        status = "critical"
    elif (used >= WARNING_PCT and not (elapsed is not None and elapsed >= WARNING_LATE_ELAPSED and used < 90.0)) or (
            used >= WARNING_PACE_PCT and elapsed is not None and elapsed < WARNING_PACE_ELAPSED
            and projected is not None and projected >= WARNING_PROJECTED_PCT):
        status = "warning"
    else:
        status = "ok"
    return {
        **out, "status": status, "remaining_pct": round(max(0.0, 100.0 - used), 1),
        "effective_used": used, "resets_in_s": None if resets_in is None else round(resets_in, 1),
        "elapsed_ratio": None if elapsed is None else round(elapsed, 3), "pace": pace, "projected_pct": projected,
    }


# ------------------------------------------------------------------------------------------- por executor
_LEVEL_SUFFIX = re.compile(r"-(minimal|low|medium|high|xhigh|max|ultra)$")
_MODELS_LIST = re.compile(r"models?\s+within\s+this\s+group\s*:\s*(.+)", re.IGNORECASE | re.DOTALL)
_FAMILIES = ("claude", "gpt", "gemini")


def _slug(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")


def group_models(group: dict[str, Any]) -> list[str]:
    """Modelos de um grupo do agy: `models`, senão a lista da `description`, senão o próprio nome do grupo."""
    models = [str(m).strip() for m in group.get("models") or [] if str(m).strip()]
    if models:
        return models
    found = _MODELS_LIST.search(str(group.get("description") or ""))
    if found:
        parts = [p.strip().rstrip(".").strip() for p in found.group(1).replace("\n", " ").split(",")]
        models = [p for p in parts if p]
        if models:
            return models
    name = str(group.get("name") or "").strip()
    return [name] if name else []


def _model_keys(model: str, model_name: str) -> list[str]:
    """Chaves normalizadas do modelo do executor (id e nome do catálogo, sem sufixo de nível nem '(família)')."""
    keys: list[str] = []
    for raw in (model, str(model_name or "").replace("(família)", "").replace("(family)", "")):
        key = _LEVEL_SUFFIX.sub("", _slug(raw))
        if key and key != "default" and not key.startswith("modelo-n") and key not in keys:
            keys.append(key)
    return keys


def _matches_exact(group: dict[str, Any], keys: list[str]) -> bool:
    for candidate in group_models(group):
        cand = _slug(candidate)
        if cand and any(key == cand or key.startswith(cand + "-") for key in keys):
            return True
    return False


def _matches_family(group: dict[str, Any], keys: list[str]) -> bool:
    """Grupo-pool (nome sem número, ex.: 'Gemini Models', 'Claude and GPT models') da família do modelo."""
    name = _slug(group.get("name"))
    if not name or re.search(r"\d", name):  # 'Gemini 4 Argon' é de um modelo só: só casa por nome exato
        return False
    tokens = set(name.split("-"))
    return any(key.split("-")[0] in tokens for key in keys if key.split("-")[0] in _FAMILIES)


def match_groups(groups: list[Any], model: str, model_name: str) -> list[dict[str, Any]]:
    """Grupos de modelos do agy que valem para este modelo (lista exata de modelos; senão a família)."""
    keys = _model_keys(model, model_name)
    valid = [g for g in groups if isinstance(g, dict)]
    exact = [g for g in valid if _matches_exact(g, keys)]
    return exact or [g for g in valid if _matches_family(g, keys)]


def _candidate(label: str, window_key: str, group: str | None, source: dict[str, Any],
               updated_at: Any, now: float) -> dict[str, Any] | None:
    assessed = assess_window(source.get("kind") or window_key, source.get("used_percentage"),
                             source.get("resets_at"), updated_at, now)
    if assessed["status"] == "unknown":
        return None
    return {"a": assessed, "window": label, "group": group or None}


def _from_windows(windows: Any, updated_at: Any, now: float) -> list[dict[str, Any]]:
    out = []
    for w in windows or []:
        if not isinstance(w, dict):
            continue
        key = str(w.get("key") or w.get("kind") or "")
        group = w.get("group") or None
        label = normalize_kind(key) if group else key  # janela de grupo: o nome do grupo vai em `group`
        cand = _candidate(label, key, group, w, updated_at, now)
        if cand:
            out.append(cand)
    return out


def _claude_candidates(rate_limits: dict[str, Any], now: float) -> list[dict[str, Any]]:
    out = []
    for field, kind in (("five_hour", "5h"), ("seven_day", "weekly"), ("spend_limit", "monthly")):
        window = rate_limits.get(field)
        if isinstance(window, dict):
            cand = _candidate(kind, kind, None, window, rate_limits.get("updated_at"), now)
            if cand:
                out.append(cand)
    return out


def _agy_candidates(entry: dict[str, Any], model: str, model_name: str, now: float) -> list[dict[str, Any]]:
    updated = entry.get("updated_at")
    out: list[dict[str, Any]] = []
    for group in match_groups(entry.get("groups") or [], model, model_name):
        for kind in ("weekly", "5h"):
            window = group.get(kind)
            if isinstance(window, dict):
                cand = _candidate(kind, kind, str(group.get("name") or ""), window, updated, now)
                if cand:
                    out.append(cand)
    if out:
        return out
    summary = entry.get("summary") if isinstance(entry.get("summary"), dict) else {}
    for kind in ("weekly", "5h"):
        window = summary.get(kind)
        if isinstance(window, dict):
            cand = _candidate(kind, kind, str(window.get("group") or ""), window, updated, now)
            if cand:
                out.append(cand)
    return out or _from_windows(entry.get("windows"), updated, now)


def _cap_on_demand(candidates: list[dict[str, Any]]) -> None:
    """
    Cursor: com o incluído (ou API/Auto) acabando mas o on-demand ainda folgado (< 85%), o plano não para:
    passa a gastar on-demand. Vira no máximo `warning` (custa dinheiro, mas não trava o executor).
    """
    on_demand = next((c for c in candidates if c["window"] == "monthly:on-demand"), None)
    if not on_demand or (on_demand["a"]["effective_used"] or 0.0) >= ON_DEMAND_HEADROOM_PCT:
        return
    for cand in candidates:
        if cand is not on_demand and SEVERITY[cand["a"]["status"]] > SEVERITY["warning"]:
            cand["a"] = {**cand["a"], "status": "warning"}
            cand["capped"] = True


def _note(cand: dict[str, Any], lang: str = "pt-BR") -> str:
    a = cand["a"]
    en = lang == "en"
    scope = (WINDOW_LABELS_EN if en else WINDOW_LABELS).get(a["kind"], cand["window"])
    if ":" in cand["window"]:  # cursor: mensal · included / on-demand
        scope = f"{scope} · {cand['window'].split(':', 1)[1]}"
    where = f"{scope} ({cand['group']})" if cand.get("group") else scope
    if a["expired"]:
        if en:
            return f"The {where} window has already renewed since the reading: no restriction."
        return f"Janela {where} já renovou desde a leitura: sem restrição."
    parts = [f"{where}: {a['effective_used']:g}% {'used' if en else 'usado'}"]
    if a["resets_in_s"] is not None:
        duration = format_duration(a["resets_in_s"], lang)
        parts.append(f"renews in {duration}" if en else f"renova em {duration}")
    if a["status"] != "ok" and a["pace"] is not None:
        parts.append(f"spending {a['pace']:g}x the even pace" if en else f"gastando {a['pace']:g}x o ritmo uniforme")
    text = ", ".join(parts)
    if cand.get("capped"):
        text += "; included is running out, it starts spending on-demand" if en else "; incluído no fim, passa a gastar on-demand"
    return text + "."


def executor_quota(cli: str, provider_id: str, model: str, model_name: str,
                   quota_by_provider: dict[str, Any] | None, rate_limits: dict[str, Any] | None,
                   now: float | None = None, lang: str = "pt-BR") -> dict[str, Any] | None:
    """
    Veredito de cota de um executor, pela janela mais crítica que vale para ele; None sem nenhum dado.

    - claude: `rate_limits` do statusLine (`five_hour`, `seven_day`, `spend_limit`); valem para todos os modelos.
    - agy: o grupo de modelos do `/usage` que contém o modelo (Argon só com Argon; Hydrogen/Flash em
      "Gemini Models"; Claude/GPT-OSS em "Claude and GPT models"); sem grupo, o resumo/janelas da IA.
    - codex: janelas 5 h e semanal. cursor: janelas mensais (incluído/API/Auto/on-demand).
    - Resultado: `status`, `used_percentage`, `remaining_pct`, `window`, `group` (se houver), `resets_at`,
      `resets_in` ('3h40m', 'renovando'), `pace`, `expired` e `note`. Janela já renovada vale 0% usado.
    """
    now = time.time() if now is None else float(now)
    entry = (quota_by_provider or {}).get(provider_id)
    entry = entry if isinstance(entry, dict) else {}
    if cli == "claude":
        candidates = _claude_candidates(rate_limits, now) if isinstance(rate_limits, dict) else []
    elif cli == "agy":
        candidates = _agy_candidates(entry, model or "", model_name or "", now) if entry else []
    elif cli in ("codex", "cursor"):
        candidates = _from_windows(entry.get("windows"), entry.get("updated_at"), now)
        if cli == "cursor":
            _cap_on_demand(candidates)
    else:
        return None
    if not candidates:
        return None
    worst = max(candidates, key=lambda c: (SEVERITY[c["a"]["status"]], c["a"]["effective_used"] or 0.0))
    a = worst["a"]
    result: dict[str, Any] = {
        "status": a["status"],
        "used_percentage": a["effective_used"],
        "remaining_pct": a["remaining_pct"],
        "window": worst["window"],
    }
    if worst["group"]:
        result["group"] = worst["group"]
    result.update(
        resets_at=a["resets_at"], resets_in=format_duration(a["resets_in_s"], lang) if a["resets_at"] else None,
        pace=a["pace"], expired=a["expired"], note=_note(worst, lang),
    )
    return result


# ------------------------------------------------------------------------------------------- polling
def window_expired_since_reading(entry: dict[str, Any], now: float) -> bool:
    """Alguma janela da leitura já renovou (`resets_at <= now`) depois de lida (`updated_at < resets_at`)."""
    updated = _num(entry.get("updated_at")) or 0.0
    for w in entry.get("windows") or []:
        reset = _epoch(w.get("resets_at")) if isinstance(w, dict) else None
        if reset is not None and reset <= now and updated < reset:
            return True
    return False


def next_refresh_delay(quota_by_provider: dict[str, Any] | None, rate_limits: dict[str, Any] | None,
                       has_active_agents: bool, base_interval: float = 600, min_interval: float = 60,
                       now: float | None = None) -> float:
    """
    Quanto esperar até a próxima leitura automática da cota (agy, cursor, codex).

    - Alguma janela renova antes de `base_interval`: acorda logo depois (+ 5 s), nunca antes de `min_interval`
      de uma leitura recente, para pegar o número novo em vez do antigo.
    - Alguma IA em warning/critical/exhausted com agentes ativos: lê com mais frequência (no máximo 120 s).
    - Senão, `base_interval`.
    `rate_limits` (Claude) chega por push do statusLine: não há o que reler, então não muda o intervalo.
    """
    _ = rate_limits
    now = time.time() if now is None else float(now)
    base, floor = float(base_interval), float(min_interval)
    delay = base
    worst = 0
    for entry in (quota_by_provider or {}).values():
        if not isinstance(entry, dict):
            continue
        checked = _num(entry.get("checked_at"))
        recent = checked is not None and now - checked < floor
        for w in entry.get("windows") or []:
            if not isinstance(w, dict):
                continue
            reset = _epoch(w.get("resets_at"))
            if reset is not None and 0 < reset - now < base:
                wake = reset - now + 5.0
                delay = min(delay, max(floor, wake) if recent else wake)
            a = assess_window(w.get("kind") or w.get("key"), w.get("used_percentage"), reset,
                              entry.get("updated_at"), now)
            worst = max(worst, SEVERITY[a["status"]])
    if has_active_agents and worst >= SEVERITY["warning"]:
        delay = min(delay, max(floor, min(base, 120.0)))
    return float(delay)
