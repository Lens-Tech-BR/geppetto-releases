"""
Extração da resposta final de um CLI genérico a partir da tela renderizada.

Sem hook de fim de turno, o app só tem a tela. As TUIs de agente (agy, Gemini CLI…) seguem o mesmo
desenho: eco do prompt → linhas de ferramenta (`● Read(...)`) e de raciocínio (`▸ Thought…` + texto
recuado) → a resposta final → uma linha divisória e o rodapé com a caixa de entrada.
"""

import re

TOOL_LINE = re.compile(r"^\s*[●•⏺✓✔]\s*[\w.-]+\(")
THOUGHT_LINE = re.compile(r"^\s*[▸▶]\s")
RULE_CHARS = set("─━═-")


def _compact(text: str) -> str:
    return "".join(text.split()).lower()


def _is_rule(line: str) -> bool:
    stripped = line.strip()
    return len(stripped) >= 8 and set(stripped) <= RULE_CHARS


def extract_answer(lines: list[str], prompt_echo: str | None) -> str:
    # 1) começa depois do eco do prompt (o fim do prompt, compactado, cabe numa linha curta)
    start = 0
    tail = _compact(prompt_echo or "")[-12:]
    if tail:
        joined_from = [_compact(line) for line in lines]
        for i in range(len(lines) - 1, -1, -1):
            # o eco pode quebrar em várias linhas: junta a linha com as 2 anteriores
            window = "".join(joined_from[max(0, i - 2): i + 1])
            if tail in window:
                start = i + 1
                break
    body = lines[start:]

    # 2) depois do último marcador de ferramenta/raciocínio
    last = -1
    for i, line in enumerate(body):
        if TOOL_LINE.match(line) or THOUGHT_LINE.match(line):
            last = i
    if last >= 0:
        answer_from = last + 1
        if THOUGHT_LINE.match(body[last]):
            # pula o texto recuado do raciocínio até a próxima linha em branco
            while answer_from < len(body) and body[answer_from].strip():
                answer_from += 1
        body = body[answer_from:]

    # 3) até a primeira linha divisória (rodapé / caixa de entrada)
    for i, line in enumerate(body):
        if _is_rule(line):
            body = body[:i]
            break

    answer = "\n".join(line.strip() for line in body).strip()
    return re.sub(r"\n{3,}", "\n\n", answer)
