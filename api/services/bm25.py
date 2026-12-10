"""BM25 em memória para coleções pequenas: os tópicos do Entendimento e os artigos da legislação.

Milhares de documentos curtos cabem num Counter por documento; a busca nas ~12 mil decisões
continua no SQLite FTS5 (api/services/busca.py).
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable

_TOKEN = re.compile(r"[a-z]{3,}")
_NAO_ASCII = re.compile(r"[^\x00-\x7f]")
# Palavras comuns demais para ajudar a achar o documento (já sem acento, como saem de termos()).
_VAZIAS_TEXTO = """
    que para com uma umas uns por pelo pela pelos pelas nao sim dos das nos nas num numa como mais menos
    qual quais quem onde quando porque pois isso isto esse essa esses essas este esta estes estas aquele
    aquela ser sao foi era sera seja pode podem deve devem tem ter tendo sobre entre ate apos sem seu sua
    seus suas ele ela eles elas voce caso casos entao tambem muito ainda mesmo mesma outro outra
"""
VAZIAS = frozenset(_VAZIAS_TEXTO.split())


def _raiz(token: str) -> str:
    # Plural simples do português: "notificações" = "notificação", "lotes" = "lote".
    if token.endswith("coes"):
        return token[:-4] + "cao"
    if token.endswith("oes"):
        return token[:-3] + "ao"
    if token.endswith("ais") and len(token) > 5:
        return token[:-3] + "al"
    if token.endswith("s") and len(token) > 4:
        return token[:-1]
    return token


def termos(texto: str, vazias: frozenset[str] = VAZIAS) -> list[str]:
    """Minúsculas, sem acento, palavras de 3+ letras, sem as muito comuns (`vazias`), no singular."""
    plano = _NAO_ASCII.sub("", unicodedata.normalize("NFD", texto.lower()))
    return [_raiz(t) for t in _TOKEN.findall(plano) if t not in vazias]


class IndiceBm25:
    """Índice BM25 de documentos já divididos em termos (veja termos())."""

    def __init__(self, documentos: Iterable[list[str]]) -> None:
        self._tf: list[Counter[str]] = []
        self._tamanho: list[int] = []
        self._df: Counter[str] = Counter()
        for tokens in documentos:
            self._tf.append(Counter(tokens))
            self._tamanho.append(len(tokens))
            self._df.update(set(tokens))

    def __len__(self) -> int:
        return len(self._tf)

    def pontuar(self, consulta: Iterable[str], k1: float = 1.5, b: float = 0.75) -> list[float]:
        """BM25 de cada documento para os termos da consulta (repetidos contam uma vez)."""
        n = len(self._tf)
        media = (sum(self._tamanho) / n) if n else 0
        termos_consulta = set(consulta)
        notas = []
        for tf, tamanho in zip(self._tf, self._tamanho, strict=True):
            nota = 0.0
            for termo in termos_consulta:
                f = tf.get(termo, 0)
                if not f:
                    continue
                df = self._df[termo]
                idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
                nota += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * tamanho / media))
            notas.append(nota)
        return notas

    def melhores(self, consulta: Iterable[str], k: int, fracao_minima: float = 0.0) -> list[int]:
        """Posições dos até k documentos com nota > 0, do melhor ao pior.

        Um documento só acompanha o primeiro se tiver pelo menos `fracao_minima` da nota dele.
        """
        notas = self.pontuar(consulta)
        ordem = sorted(range(len(notas)), key=lambda i: -notas[i])
        if not ordem or notas[ordem[0]] <= 0:
            return []
        corte = max(fracao_minima * notas[ordem[0]], 1e-12)
        return [i for i in ordem[:k] if notas[i] >= corte]
