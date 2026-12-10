"""Legislação municipal dividida em artigos e itens (site_data/legislacao.jsonl), na redação vigente.

O JSONL é o mesmo do site (gerado por preparar_pareceres.py --legislacao): o texto de cada
norma, os trechos riscados (redação revogada) e os dispositivos já divididos, com início, fim
e se foram revogados. Aqui só se lê: o texto vigente é o do dispositivo sem os trechos riscados.

Três buscas: por texto (BM25 nos dispositivos vigentes), por artigo de uma norma ("Lei 9.725",
"12") e pela citação de um auto do SIF ("LEI 9725/09 - ART. 12, DECRETO 13842/10, ART. 84").
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from api.citacoes import Norma, chave_norma, citacoes, norma_citada, numero_artigo
from api.config import Settings
from api.services.bm25 import IndiceBm25, termos

MAX_DISPOSITIVOS = 3
FRACAO_MINIMA = 0.5
_CATEGORIA = re.compile(r"^(Lei|Decreto)\s+([\d.]+)$")


class LegislacaoIndisponivel(RuntimeError):
    """O JSONL da legislação não existe."""


@dataclass(frozen=True)
class Dispositivo:
    id: str  # estável: "arquivo#id do dispositivo"
    norma: str  # "Lei 9.725"
    tipo: str  # artigo, item ou preambulo
    numero: str  # "12", "45-A"; vazio no preâmbulo
    rotulo: str  # "Art. 12", "Anexo I, item 3"
    contexto: str  # capítulo e seção
    texto: str  # redação vigente (sem os trechos riscados); vazio se revogado
    revogado: bool
    arquivo: str
    link: str | None

    @property
    def titulo(self) -> str:
        return f"{self.norma}, {self.rotulo}"


def vigente(texto: str, inicio: int, fim: int, riscado: list[list[int]]) -> str:
    """O trecho [inicio, fim) sem as partes riscadas (redação revogada)."""
    partes, pos = [], inicio
    for a, b in sorted(riscado):
        if b <= pos or a >= fim:
            continue
        partes.append(texto[pos:a])
        pos = max(pos, b)
    partes.append(texto[pos:fim])
    blocos = (re.sub(r"[ \t]+", " ", bloco).strip() for bloco in re.split(r"\n\s*\n", "".join(partes)))
    return "\n\n".join(b for b in blocos if b)


def chave_da_categoria(categoria: str) -> Norma | None:
    m = _CATEGORIA.match(categoria.strip())
    return chave_norma(m.group(1), m.group(2)) if m else None


@dataclass
class Legislacao:
    dispositivos: list[Dispositivo]
    _vigentes: list[Dispositivo] = field(init=False, repr=False)
    _indice: IndiceBm25 = field(init=False, repr=False)
    _por_artigo: dict[tuple[Norma, str], list[Dispositivo]] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._vigentes = [d for d in self.dispositivos if not d.revogado and d.texto]
        self._indice = IndiceBm25(termos(f"{d.norma} {d.rotulo} {d.contexto} {d.texto}") for d in self._vigentes)
        self._por_artigo = {}
        for d in self.dispositivos:
            chave = chave_da_categoria(d.norma)
            if chave and d.tipo == "artigo":
                self._por_artigo.setdefault((chave, d.numero), []).append(d)

    def normas(self) -> list[str]:
        return sorted({d.norma for d in self.dispositivos}, key=lambda n: chave_da_categoria(n) or ("", 0))

    def buscar(self, consulta: str, k: int = MAX_DISPOSITIVOS) -> list[Dispositivo]:
        """Os dispositivos vigentes que tratam da consulta, do mais ao menos relevante."""
        return [self._vigentes[i] for i in self._indice.melhores(termos(consulta), k, FRACAO_MINIMA)]

    def _artigo(self, chave: Norma, numero: str) -> list[Dispositivo]:
        # A redação antiga riscada e a nova formam duas unidades do mesmo artigo: vale a vigente.
        # Só revogado: devolve uma unidade, para dizer que foi revogado.
        unidades = self._por_artigo.get((chave, numero), [])
        return [d for d in unidades if not d.revogado] or unidades[:1]

    def artigo(self, norma: str, artigo: str) -> list[Dispositivo]:
        """O artigo pedido ("Lei 9.725", "art. 12") na redação vigente; lista vazia se não existe no acervo."""
        chave, numero = norma_citada(norma), numero_artigo(artigo)
        return self._artigo(chave, numero) if chave and numero else []

    def citados(self, dispositivo_sif: str) -> list[Dispositivo]:
        """Os artigos citados num 'dispositivo legal transgredido' do SIF que existem no acervo."""
        return [d for chave, numero in sorted(citacoes(dispositivo_sif)) for d in self._artigo(chave, numero)]


def _dispositivos(doc: dict) -> list[Dispositivo]:
    texto, riscado = doc.get("texto") or "", doc.get("riscado") or []
    saida = []
    for d in doc.get("dispositivos") or []:
        revogado = bool(d.get("revogado"))
        saida.append(
            Dispositivo(
                id=f"{doc.get('nome_arquivo', '')}#{d.get('id', '')}",
                norma=doc.get("categoria") or "",
                tipo=d.get("tipo") or "",
                numero=d.get("numero") or "",
                rotulo=d.get("rotulo") or "",
                contexto=d.get("contexto") or "",
                texto="" if revogado else vigente(texto, d["inicio"], d["fim"], riscado),
                revogado=revogado,
                arquivo=doc.get("nome_arquivo") or "",
                link=doc.get("drive_view_url"),
            )
        )
    return saida


@lru_cache(maxsize=2)
def _carregar(caminho: Path) -> Legislacao:
    if not caminho.is_file():
        raise LegislacaoIndisponivel(f"Legislação não encontrada em {caminho.name}")
    dispositivos: list[Dispositivo] = []
    with caminho.open(encoding="utf-8") as fh:
        for linha in fh:
            if linha.strip():
                dispositivos.extend(_dispositivos(json.loads(linha)))
    return Legislacao(dispositivos)


def carregar(settings: Settings) -> Legislacao:
    return _carregar(settings.legislacao or settings.dados_dir / "legislacao.jsonl")
