"""Detecção de "o CLI está esperando uma resposta do usuário" pela tela assentada.

CLIs sem hook de fim de turno (agy, gemini, codex, cursor) só têm o silêncio do terminal como sinal.
Um menu interativo ou uma pergunta aberta também silenciam, então sem esta leitura eles seriam
tratados como "demanda concluída". A função olha só as últimas linhas visíveis (o chamador garante
que a tela já assentou) e distingue:

- permissão ("Do you want to…", "Allow once", "(y/n)"…): `manager.ATTENTION_PHRASES`, que o executor
  NEGA (Esc + DENIED_NOTE). Nada aqui toca nesse caminho;
- pedido de informação (menu de escolha, pergunta aberta/numerada): este módulo. Nunca é negado:
  só o usuário sabe a resposta, vira `needs_user`.

A caixa de input ociosa de cada CLI (">" vazio do agy, "│ > Type your message…" do gemini, "› Ask Codex to do
anything" + "? for shortcuts" do codex, "→ Add a follow-up" do cursor, `❯ Try "…"` do claude) não bate com nenhum
marcador e não conta como lista com cursor (placeholder, rodapé e linha de status são descartados), então continua
sendo fim de turno normal.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

TAIL_LINES = 12  # últimas linhas não vazias da tela que entram na análise

# Comparados sem espaços e em minúsculas (as TUIs posicionam as palavras por cursor).
MARKERS = (
    "entertoselect", "usearrowkeys", "usethearrowkeys", "↑/↓", "↑↓tonavigate", "esctocancel",
    "pressentertoconfirm", "typeyouranswer", "[y/n]", "(y/n)", "selectanoption", "chooseanoption",
    "chooseone", "selectone", "chooseyour", "spacetoselect", "spacebartoselect", "selectallthatapply",
    "entertoconfirm", "yes,proceed", "allowalways",
)
# "(esc to cancel, 5s)" é o rodapé de um modelo ainda trabalhando (spinner), não um menu.
_SPINNER_RE = re.compile(r"\(esc to cancel[,)]", re.IGNORECASE)
_BRAILLE_RE = re.compile("[⠀-⣿]")
_CURSOR_GLYPHS = "❯›▶"  # cursor de seleção
_RADIO_GLYPHS = "●○◉◯"  # opções marcada/desmarcada
_BORDER = "│┃|║ \t"
_NUMBERED_RE = re.compile(r"^(\d{1,2})[.)]\s+\S")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-_]")


# Linhas de atividade do CLI (chamada de ferramenta, resumo "● Explored 2 files (…)", tarefa "● [01:11:13] … running"
# e "○ Thought for 6.6s (…)") não são opções de menu, mesmo com glifo ●/○ colado uma na outra.
_TOOL_LINE_RE = re.compile(
    r"^[●•⏺✓✔]\s*(?:[\w.-]+\(|(?:explored|ran|edited|created|deleted|read|wrote|searched|updated)\b"
    r"|\[\d{2}:\d{2}:\d{2}\])",
    re.IGNORECASE,
)
_THOUGHT_LINE_RE = re.compile(r"^[▸▶○◯●•]\s*thought\b", re.IGNORECASE)
_RULE_CHARS = set("─━═-╭╮╰╯┌┐└┘")


def _strip_border(row: str) -> str:
    """Linha sem ANSI e sem a borda de caixa ("│ … │") que várias TUIs desenham em volta; mantém o recuo."""
    text = _ANSI_RE.sub("", row).rstrip().rstrip(_BORDER)
    return re.sub(r"^[│┃|║]", " ", text.lstrip("\t")) if text[:1] in "│┃|║" else text


def _is_rule(line: str) -> bool:
    stripped = line.strip()
    return len(stripped) >= 8 and set(stripped) <= _RULE_CHARS


def _tail(rows: Iterable[str]) -> list[str]:
    lines = [_strip_border(r) for r in rows]
    return [line for line in lines if line.strip()][-TAIL_LINES:]


def _is_ui_hint_line(line: str) -> bool:
    """Quando a caixa de input ociosa já está na tela, só dicas explícitas de menu (não prosa) contam."""
    stripped = line.strip()
    if "·" in stripped or "↑/↓" in stripped or "↑↓" in stripped:
        return True
    if stripped.startswith(("(", "[")):
        return True
    return len(stripped) <= 60 and stripped.endswith(("?", "]", ")", ":"))


def _has_marker(lines: list[str], idle_composer: bool = False) -> bool:
    for line in lines:
        if _SPINNER_RE.search(line) or _BRAILLE_RE.search(line):
            continue
        squashed = "".join(line.split()).lower()
        if any(m in squashed for m in MARKERS):
            if idle_composer and not _is_ui_hint_line(line):
                continue
            return True
    return False


# Caixa de input ociosa de cada CLI (Codex "› Ask Codex to do anything", Cursor "→ Add a follow-up", Claude Code
# `❯ Try "…"`, Gemini ">   Type your message…"): o placeholder fica depois de um glifo parecido com cursor e o
# rodapé/linha de status vem alinhado ao texto logo abaixo. Nada disso é opção de menu.
_PLACEHOLDER_RE = re.compile(
    r"^(?:ask\s+(?:\S+\s+)?(?:to\s+do\s+)?anything|add\s+a\s+follow-?up|type\s+your\s+(?:message|prompt)"
    r"|enter\s+your\s+(?:message|prompt)|send\s+a\s+message|try\s+[\"“'])",
    re.IGNORECASE,
)
_PROMPT_GLYPHS = _CURSOR_GLYPHS + "→>"  # glifos que antecedem o placeholder da caixa de input
# Dicas de rodapé (comparadas sem espaços, minúsculas): nunca são opção de menu vizinha do cursor.
_IDLE_FOOTERS = ("forshortcuts", "foragents", "contextleft", "esctointerrupt", "tabtoqueue", "shift+tabtocycle")
# Dicas que só existem com a caixa de input ociosa à vista: com elas na base da tela, a lista com cursor é descartada.
# "97% context left" (codex) e "shift+tab to cycle" (agy) ficam fixos na barra de status MESMO com um menu aberto
# acima: não provam caixa ociosa (a do agy sai de `_has_framed_prompt`, a do codex/cursor/claude do placeholder).
_COMPOSER_FOOTERS = ("forshortcuts", "foragents")
_CHECKBOX_RE = re.compile(r"^(?:\[[ xX✓✔]\]|[☐☒☑])\s*\S")
_NUMBERED_ITEM_RE = re.compile(r"^\d{1,2}[.)]\s+\S")
_COMPOSER_TAIL = 8  # linhas finais onde a caixa de input ociosa (placeholder/rodapé) é procurada
# Linha de status do CLI: "GPT-6-Astra low · ~/Herd/proj · título", "Grok 4.7 256K · 12%   Run Everything",
# "~/Herd/proj · main". Separador " · " com caminho, porcentagem ou nome de modelo (ou só um caminho).
_PATH_RE = re.compile(r"(?:^|\s)(?:~|\.{1,2})?/[\w.~-]|(?:^|\s)[A-Za-z]:\\")
_BARE_PATH_RE = re.compile(r"^(?:~|\.{1,2})?/\S+(?:\s+\(\S+\))?$")
_PERCENT_RE = re.compile(r"\d+(?:\.\d+)?\s*%")
_MODEL_RE = re.compile(
    r"\b(?:gpt|gemini|claude|grok|composer|opus|sonnet|haiku|fable|codex|astra|luna)\b", re.IGNORECASE)


def _is_placeholder(line: str) -> bool:
    """Texto de placeholder da caixa de input ociosa (com ou sem o glifo na frente)."""
    return bool(_PLACEHOLDER_RE.match(line.strip().lstrip(_PROMPT_GLYPHS + "│").strip()))


def _is_status_line(line: str) -> bool:
    text = line.strip()
    if _BARE_PATH_RE.match(text):
        return True
    if " · " not in text or _NUMBERED_RE.match(text):
        return False
    return bool(_PATH_RE.search(text) or _PERCENT_RE.search(text) or _MODEL_RE.search(text))


def _is_idle_chrome(line: str) -> bool:
    """Rodapé, linha de status ou placeholder da caixa de input: nunca uma opção de menu."""
    squashed = "".join(line.split()).lower()
    return _is_placeholder(line) or _is_status_line(line) or any(f in squashed for f in _IDLE_FOOTERS)


def _has_framed_prompt(tail: list[str]) -> bool:
    """Prompt vazio ou de modo do CLI emoldurado por linhas divisórias (ex.: `────\\n>\\n────`)."""
    for i in range(len(tail) - 2):
        if not _is_rule(tail[i]) or not _is_rule(tail[i + 2]):
            continue
        mid = tail[i + 1].strip()
        if mid[:1] in _PROMPT_GLYPHS and (len(mid) <= 2 or "mode" in mid.lower()):
            return True
    return False


def _has_idle_composer(lines: list[str]) -> bool:
    """A base da tela é a caixa de input ociosa de um CLI (placeholder ou rodapé de caixa ociosa)."""
    tail = lines[-_COMPOSER_TAIL:]
    for line in tail:
        squashed = "".join(line.split()).lower()
        if _is_placeholder(line) or any(f in squashed for f in _COMPOSER_FOOTERS):
            return True
    return _has_framed_prompt(tail)


def has_idle_composer(rows: Iterable[str]) -> bool:
    """True se as últimas linhas da tela mostram a caixa de input ociosa de um CLI."""
    lines = _tail(rows)
    return bool(lines) and _has_idle_composer(lines)


def _has_selection_list(lines: list[str], idle_composer: bool = False) -> bool:
    """Lista de opções: cursor ("❯ A") com outra opção alinhada logo acima/abaixo, ou radio "●"/"○" juntos.

    Placeholder de input não é opção com cursor, linha de status/rodapé não é opção vizinha, e com a caixa de input
    ociosa na base da tela só valem formas inequívocas de menu: cursor sobre item numerado com o próximo item logo
    abaixo, radios ●/○ adjacentes e checkboxes junto de um marcador ou pergunta."""
    glyph = [
        (i, line.strip())
        for i, line in enumerate(lines)
        if line.strip()[:1] in _CURSOR_GLYPHS + _RADIO_GLYPHS
        and not _TOOL_LINE_RE.match(line.strip())
        and not _THOUGHT_LINE_RE.match(line.strip())
    ]
    glyph = [(i, t) for i, t in glyph if len(t) > 2]
    checkboxes = sum(1 for line in lines if _CHECKBOX_RE.match(line.strip()))
    if checkboxes >= 2 and (not idle_composer or _has_marker(lines, True) or any(
            line.strip().endswith("?") for line in lines)):
        return True
    if idle_composer:
        for i, text in glyph:
            if text[0] in "●◉":
                if any(0 <= j < len(lines) and lines[j].strip()[:1] in "○◯" and len(lines[j].strip()) > 2
                       for j in (i - 1, i + 1)):
                    return True
            elif text[0] in _CURSOR_GLYPHS and _NUMBERED_ITEM_RE.match(text[1:].strip()):
                if any(_NUMBERED_ITEM_RE.match(lines[j].strip().lstrip(_CURSOR_GLYPHS).strip())
                       for j in (i + 1, i + 2) if j < len(lines)):
                    return True
        return False
    if any(t[0] in "●◉" for _, t in glyph) and any(t[0] in "○◯" for _, t in glyph):
        return True
    for i, text in glyph:
        if text[0] not in _CURSOR_GLYPHS or _is_placeholder(text):
            continue
        indent = len(lines[i]) - len(lines[i].lstrip())
        for j in (i - 1, i + 1, i + 2):
            if not 0 <= j < len(lines):
                continue
            other = lines[j]
            if other.strip()[:1] in _CURSOR_GLYPHS + _RADIO_GLYPHS:
                return True
            aligned = len(other) - len(other.lstrip()) >= indent + 2
            if aligned and not other.strip().endswith("?") and not _is_idle_chrome(other):
                return True
    return False


def _has_numbered_question(lines: list[str]) -> bool:
    """Linha terminada em "?" seguida de opções "1." e "2."."""
    for i, line in enumerate(lines):
        if not line.strip().endswith("?"):
            continue
        nums = []
        for nxt in lines[i + 1:i + 8]:
            m = _NUMBERED_RE.match(nxt.strip().lstrip(_CURSOR_GLYPHS).strip())
            if m:
                nums.append(int(m.group(1)))
        if 1 in nums and 2 in nums:
            return True
    return False


def _has_open_dialog_question(lines: list[str], idle_composer: bool) -> bool:
    """Sem a caixa de input ociosa à vista, o CLI parou no meio do turno num prompt/diálogo: se a última linha útil
    é uma pergunta ("?"), espera o usuário. Com a caixa ociosa, uma pergunta de cortesia no fim ("Quer testar mais
    algo?") é só o encerramento do turno e continua sendo "Demanda concluída"."""
    if idle_composer:
        return False
    for line in reversed(lines):
        text = line.strip()
        if not text or _is_rule(text):
            continue
        if len(text) <= 2 and text[:1] in _PROMPT_GLYPHS:
            continue
        if _SPINNER_RE.search(text) or _BRAILLE_RE.search(text) or _is_idle_chrome(text):
            continue
        return text.endswith("?")
    return False


def detect_input_request(rows: Iterable[str]) -> bool:
    """True se as últimas linhas da tela (já assentada) mostram um menu ou pergunta esperando o usuário."""
    lines = _tail(rows)
    if not lines:
        return False
    idle = _has_idle_composer(lines)
    return (_has_marker(lines, idle) or _has_selection_list(lines, idle) or _has_numbered_question(lines)
            or _has_open_dialog_question(lines, idle))
