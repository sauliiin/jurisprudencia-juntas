"""Citações de normas e artigos ("LEI 9725/09 - ART. 12"), como aparecem nos autos do SIF.

Só biblioteca padrão: usado pela API (busca na legislação e ferramentas do agente) e pelo
treino da IA do site (treinar_ia.py), que liga cada auto aos artigos que ele cita.
"""

from __future__ import annotations

import re
import unicodedata

_CIT_NORMA = re.compile(
    r"\b(LEI|DECRETO|DEC)\.?\s*(?:MUNICIPAL\s*)?(?:N\s*[O.]?\s*)?(\d{1,2}\.?\d{3})(?:\s*/\s*\d{2,4})?"
)
_CIT_PARAGRAFO = re.compile(r"§+\s*\d+\s*O?|PARAGRAFO\s+\d+\s*O?")
_CIT_INTERVALO = re.compile(r"(\d+)\s*O?\s+(?:A|ATE)\s+(\d+)")
_CIT_ARTIGO = re.compile(r"(\d+)(?:\s*O)?(?:\s*-\s*([A-Z])(?![A-Z])|([A-Z])(?![A-Z0-9]))?")
_PREFIXO_ARTIGO = re.compile(r"^\s*ART(?:IGO)?S?\b\.?\s*")

Norma = tuple[str, int]


def chave_norma(tipo: str, numero: str | int) -> Norma:
    """('Lei', '9.725') -> ('lei', 9725): a mesma chave para o acervo e para o SIF."""
    return ("lei" if tipo.strip().upper().startswith("LEI") else "decreto", int(str(numero).replace(".", "")))


def _plano(s: str) -> str:
    s = unicodedata.normalize("NFD", s.upper())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.replace("º", "O").replace("°", "O")


def _expandir_intervalo(m: re.Match[str]) -> str:
    a, b = int(m.group(1)), int(m.group(2))
    return ", ".join(str(n) for n in range(a, b + 1)) if 0 < b - a < 30 else m.group(0)


def citacoes(dispositivo: str) -> set[tuple[Norma, str]]:
    """Artigos citados no 'DISPOSITIVO LEGAL TRANSGREDIDO' de um auto.

    'LEI 9725/09 - ART. 31, DECRETO 13842/10, ARTS. 84, CAPUT E 89' ->
    {(('lei', 9725), '31'), (('decreto', 13842), '84'), (('decreto', 13842), '89')}
    Parágrafos e incisos são ignorados; intervalos ('ARTS. 41 A 44') são expandidos.
    """
    s = _plano(dispositivo or "")
    normas = list(_CIT_NORMA.finditer(s))
    saida = set()
    for k, m in enumerate(normas):
        trecho = s[m.end() : normas[k + 1].start() if k + 1 < len(normas) else len(s)]
        a = trecho.find("ART")
        if a < 0:
            continue
        trecho = _CIT_INTERVALO.sub(_expandir_intervalo, _CIT_PARAGRAFO.sub(" ", trecho[a:]))
        norma = chave_norma(m.group(1), m.group(2))
        for n in _CIT_ARTIGO.finditer(trecho):
            sufixo = n.group(2) or n.group(3)
            saida.add((norma, n.group(1) + (f"-{sufixo}" if sufixo else "")))
    return saida


def norma_citada(texto: str) -> Norma | None:
    """'Lei nº 9.725/09' -> ('lei', 9725); None se o texto não cita lei nem decreto."""
    m = _CIT_NORMA.search(_plano(texto or ""))
    return chave_norma(m.group(1), m.group(2)) if m else None


def numero_artigo(texto: str) -> str | None:
    """'art. 45-A', '45A', '12º' -> '45-A', '45-A', '12' (o formato do acervo); None se não há número."""
    m = _CIT_ARTIGO.search(_PREFIXO_ARTIGO.sub("", _plano(texto or "")))
    if not m:
        return None
    sufixo = m.group(2) or m.group(3)
    return m.group(1) + (f"-{sufixo}" if sufixo else "")
