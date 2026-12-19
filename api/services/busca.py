"""Busca FTS5 no índice público (as consultas do antigo site_server.py) e contagem de resultados."""

from __future__ import annotations

import math
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from urllib.parse import quote

from api.services import resultados
from api.services.bm25 import VAZIAS, termos


class ConsultaInvalida(ValueError):
    """A consulta não é uma expressão FTS5 válida."""


@dataclass(frozen=True)
class ParametrosBusca:
    q: str = ""
    resultado: str = "todos"
    instancia: str = "todas"
    modo: str = "phrase"
    mes: str = ""
    ano: str = ""
    ordem: str = "relevancia"
    limit: int = 50
    offset: int = 0


def _tokens(query: str) -> list[str]:
    return re.findall(r"[\w]+", query, flags=re.UNICODE)


def fts_query(query: str, mode: str = "phrase") -> str:
    """Expressão FTS5: frase exata ou todas as palavras como prefixo."""
    if mode in {"words", "any"}:
        return " AND ".join(f'"{token}"*' for token in _tokens(query))
    escaped = query.replace('"', '""')
    return f'"{escaped}"'


def date_fts_query(mes: str, ano: str) -> str:
    """Filtro de data como frase ("março de 2025"), igual ao do modo estático."""
    if not ano:
        return ""
    phrase = (f"{mes} de {ano}" if mes else f"de {ano}").replace('"', '""')
    return f'"{phrase}"'


def file_url(file_id: str) -> str:
    return f"/api/file/{quote(file_id, safe='')}"


def _drive(file_id: str, sufixo: str) -> str:
    return f"https://drive.google.com/file/d/{quote(file_id, safe='')}/{sufixo}"


def link_do_drive(file_id: str) -> str:
    """Link de visualização do arquivo público no Google Drive."""
    return _drive(file_id, "view")


def _ext(nome: str) -> str:
    return Path(nome).suffix.lower().lstrip(".")


def _com_urls(item: dict) -> dict:
    item["file_url"] = file_url(item["file_id"])
    publico = item.get("drive_file_id_publico")
    item["drive_view_url"] = _drive(publico, "view") if publico else None
    item["drive_preview_url"] = _drive(publico, "preview") if publico else None
    item["ext"] = _ext(item.get("nome_arquivo") or "")
    return item


def autos(con: sqlite3.Connection, file_id: str) -> list[dict]:
    rows = con.execute(
        """
        SELECT numero, infracao, dispositivo_legal_transgredido,
               local_constatacao, lei, pdf_encontrado
          FROM autos
         WHERE voto_file_id = ?
         ORDER BY numero
        """,
        (file_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def stats(con: sqlite3.Connection) -> dict:
    pulados = con.execute("SELECT valor FROM meta WHERE chave = 'pulados'").fetchone()
    return {
        "votos": con.execute("SELECT count(*) FROM votos").fetchone()[0],
        "autos": con.execute("SELECT count(*) FROM autos").fetchone()[0],
        "pulados": int(pulados[0]) if pulados else 0,
    }


_CAMPOS = """v.file_id, v.nome_arquivo, v.instancia, v.decisao_instancia, v.protocolo,
             v.assunto, v.data, v.resultado, v.drive_file_id_publico"""


# Decisões sem data ficam no fim nas duas ordens por data; o empate desce para o ranking.
_POR_DATA = {"recentes": "v.data IS NULL, v.data DESC", "antigas": "v.data IS NULL, v.data ASC"}


def buscar(con: sqlite3.Connection, p: ParametrosBusca) -> dict:
    """Busca paginada: FTS5 com ranking BM25 ou, sem consulta, as decisões mais recentes.

    ordem="recentes" ou "antigas" ordena pela data da decisão em vez da relevância.
    """
    por_data = _POR_DATA.get(p.ordem)
    where_filtros = ""
    filtro: list[str] = []
    if p.resultado in resultados.GRUPOS:
        where_filtros += " AND v.grupo_resultado = ?"
        filtro.append(p.resultado)
    if p.instancia in {"1a_instancia", "2a_instancia"}:
        where_filtros += " AND v.instancia = ?"
        filtro.append(p.instancia)

    query = p.q.strip()
    date_match = date_fts_query(p.mes.strip(), p.ano.strip())
    try:
        if query or date_match:
            parts = [fts_query(query, p.modo)] if query else []
            if date_match:
                parts.append(date_match)
            match = " ".join(part for part in parts if part)
            if not match:
                return {"items": [], "total": 0, "limit": p.limit, "offset": p.offset}
            total = con.execute(
                "SELECT count(*) FROM votos_fts f JOIN votos v ON v.file_id = f.file_id "
                "WHERE votos_fts MATCH ?" + where_filtros,
                [match, *filtro],
            ).fetchone()[0]
            rows = con.execute(
                f"""
                SELECT {_CAMPOS},
                       snippet(votos_fts, -1, '<mark>', '</mark>', '...', 42) AS trecho,
                       bm25(votos_fts) AS rank
                  FROM votos_fts f
                  JOIN votos v ON v.file_id = f.file_id
                 WHERE votos_fts MATCH ?{where_filtros}
                 ORDER BY {f"{por_data}, rank" if por_data else "rank"}
                 LIMIT ? OFFSET ?
                """,
                [match, *filtro, p.limit, p.offset],
            ).fetchall()
        else:
            total = con.execute("SELECT count(*) FROM votos v WHERE 1=1" + where_filtros, filtro).fetchone()[0]
            # Sem consulta: as mais recentes (o índice público não tem a data de indexação
            # do pipeline; a data da decisão faz o mesmo papel).
            rows = con.execute(
                f"""
                SELECT {_CAMPOS}, substr(v.texto, 1, 420) AS trecho, 0 AS rank
                  FROM votos v
                 WHERE 1=1{where_filtros}
                 ORDER BY {por_data or _POR_DATA["recentes"]}, v.rowid
                 LIMIT ? OFFSET ?
                """,
                [*filtro, p.limit, p.offset],
            ).fetchall()
    except sqlite3.OperationalError as exc:
        if "fts5" in str(exc).lower() or "syntax" in str(exc).lower():
            raise ConsultaInvalida(str(exc)) from exc
        raise

    items = []
    for row in rows:
        item = _com_urls(dict(row))
        item["trecho"] = item["trecho"] or ""
        item["autos"] = autos(con, item["file_id"])
        items.append(item)
    return {"items": items, "total": total, "limit": p.limit, "offset": p.offset}


def voto(con: sqlite3.Connection, file_id: str) -> dict | None:
    row = con.execute(f"SELECT {_CAMPOS.replace('v.', '')}, texto FROM votos WHERE file_id = ?", (file_id,)).fetchone()
    if not row:
        return None
    payload = _com_urls(dict(row))
    payload["texto_preview"] = payload.pop("texto") or ""
    payload["autos"] = autos(con, file_id)
    return payload


def caminho_do_arquivo(con: sqlite3.Connection, file_id: str, raiz: Path) -> tuple[Path, str] | None:
    """Caminho do original dentro de `raiz` e o nome (mascarado) para o download."""
    row = con.execute("SELECT arquivo, nome_arquivo FROM votos WHERE file_id = ?", (file_id,)).fetchone()
    if not row or not row["arquivo"]:
        return None
    raiz = raiz.resolve()
    caminho = (raiz / row["arquivo"]).resolve()
    if not caminho.is_relative_to(raiz) or not caminho.is_file():
        return None
    return caminho, row["nome_arquivo"]


# ---------- Contagem de resultados por infração ----------

MAX_INFRACOES_PARECIDAS = 5


def _contagem_vazia() -> dict:
    return {
        "total": 0,
        "sem_resultado": 0,
        "por_resultado": dict.fromkeys(resultados.CATEGORIAS, 0),
        "por_efeito": dict.fromkeys(resultados.EFEITOS, 0),
    }


def _somar(destino: dict, resultado: str | None, instancia: str, n: int) -> None:
    cat = resultados.categoria(resultado)
    destino["total"] += n
    destino["por_resultado"][cat] += n
    destino["por_efeito"][resultados.efeito_no_auto(resultado, instancia)] += n
    if cat == resultados.SEM_RESULTADO:
        destino["sem_resultado"] += n


# Na infração, "sem", "com" e "não" mudam o sentido: "obra sem alvará" não é "obra com alvará
# desrespeitando o projeto".
_VAZIAS_INFRACAO = VAZIAS - {"sem", "com", "nao"}


# Palavras de enunciado ("analise o auto... com a base legal") não indicam a infração.
_VAZIAS_TAREFA = _VAZIAS_INFRACAO | frozenset(
    [
        "auto",
        "infracao",
        "base",
        "legal",
        "junta",
        "julgar",
        "julgam",
        "julgado",
        "julgada",
        "julgamento",
        "analise",
        "analisar",
        "diga",
        "dizer",
        "costumam",
        "costuma",
        "decisao",
        "recurso",
        "acervo",
    ]
)


def _negados(lista: list[str] | tuple[str, ...]) -> frozenset[str]:
    """Termos logo depois de "não": em "EDIFICAÇÃO NÃO RESIDENCIAL", "residencial" está negado."""
    return frozenset(seguinte for termo, seguinte in pairwise(lista) if termo == "nao")


@dataclass(frozen=True)
class Infracao:
    nome: str = field(compare=False)
    grafias: tuple[str, ...] = field(compare=False)
    decisoes: int = field(compare=False)
    termos: frozenset[str]
    negados: frozenset[str] = field(default=frozenset(), compare=False)

    def contradiz(self, lista: list[str]) -> bool:
        """O texto afirma um termo que a infração nega ("residencial" x "NÃO RESIDENCIAL")."""
        return bool(self.negados & (set(lista) - _negados(lista)))


def infracoes(con: sqlite3.Connection) -> list[Infracao]:
    """Infrações distintas dos autos, com as grafias do SIF agrupadas ("EXECUçãO" = "EXECUÇÃO").

    `decisoes` conta as decisões distintas em que a infração aparece.
    """
    grupos: dict[tuple[str, ...], dict[str, set[str]]] = {}
    for nome, file_id in con.execute("SELECT DISTINCT infracao, voto_file_id FROM autos WHERE infracao != ''"):
        chave = tuple(termos(nome, _VAZIAS_INFRACAO)) or (nome,)
        grupos.setdefault(chave, {}).setdefault(nome, set()).add(file_id)
    saida = []
    for chave, grafias in grupos.items():
        mais_usada = max(grafias, key=lambda g: (len(grafias[g]), g))
        saida.append(
            Infracao(
                nome=mais_usada.upper(),
                grafias=tuple(sorted(grafias)),
                decisoes=len(set().union(*grafias.values())),
                termos=frozenset(chave),
                negados=_negados(chave),
            )
        )
    return sorted(saida, key=lambda i: (-i.decisoes, i.nome))


def infracao_mais_proxima(con: sqlite3.Connection, texto: str, minimo: int = 2) -> tuple[Infracao, list[str]] | None:
    """A infração que mais partilha termos raros com um texto livre, e esses termos na ordem do texto.

    Para o roteiro fixo do agente, que não tem modelo para escolher: "Analise o auto por obra sem
    alvará..." -> a infração de obra sem alvará com mais decisões e ["obra", "sem", "alvara"].
    """
    alvo = termos(texto, _VAZIAS_TAREFA)
    todas = infracoes(con)
    df: Counter[str] = Counter(t for i in todas for t in i.termos)

    def nota(i: Infracao) -> float:
        return sum(math.log(1 + len(todas) / df[t]) for t in set(alvo) & i.termos)

    candidatas = [i for i in todas if len(set(alvo) & i.termos) >= minimo and not i.contradiz(alvo)]
    if not candidatas:
        return None
    melhor = max(candidatas, key=lambda i: (len(set(alvo) & i.termos), nota(i), i.decisoes))
    return melhor, list(dict.fromkeys(t for t in alvo if t in melhor.termos))


def contar_resultados(con: sqlite3.Connection, infracao: str, instancia: str = "todas") -> dict:
    """Quantas decisões de uma infração tiveram cada resultado: contagem exata, feita no SQL.

    `infracao` é comparada sem acento, caixa ou plural com as infrações dos autos: vale a
    infração idêntica ou, se não houver, todas as que contêm os termos dela sem negar nenhum
    ("edificação residencial" não soma "EDIFICAÇÃO NÃO RESIDENCIAL"). Sem nenhuma,
    `parecidas` lista as mais próximas, para tentar de novo com o nome exato. Cada decisão
    conta uma vez, mesmo com vários autos da mesma infração.
    """
    lista = termos(infracao, _VAZIAS_INFRACAO)
    alvo = frozenset(lista)
    todas = infracoes(con)
    casadas = [i for i in todas if alvo and i.termos == alvo] or [
        i for i in todas if alvo and alvo <= i.termos and not i.contradiz(lista)
    ]
    saida: dict = {
        "consulta": infracao,
        "instancia": instancia,
        "infracoes": [{"infracao": i.nome, "decisoes": i.decisoes} for i in casadas],
        "parecidas": [],
        **_contagem_vazia(),
        "por_instancia": {},
    }
    if not casadas:
        perto = sorted((i for i in todas if alvo & i.termos), key=lambda i: (-len(alvo & i.termos), -i.decisoes))
        saida["parecidas"] = [{"infracao": i.nome, "decisoes": i.decisoes} for i in perto[:MAX_INFRACOES_PARECIDAS]]
        return saida

    valores: list[str] = [g for i in casadas for g in i.grafias]
    marcas = ", ".join("?" * len(valores))
    filtro = ""
    if instancia in {"1a_instancia", "2a_instancia"}:
        filtro = " AND v.instancia = ?"
        valores.append(instancia)
    rows = con.execute(
        f"""
        SELECT v.instancia, v.resultado, count(*)
          FROM votos v
         WHERE v.file_id IN (SELECT voto_file_id FROM autos WHERE infracao IN ({marcas})){filtro}
         GROUP BY v.instancia, v.resultado
        """,
        valores,
    ).fetchall()
    for inst, resultado, n in rows:
        _somar(saida, resultado, inst, n)
        _somar(saida["por_instancia"].setdefault(inst, _contagem_vazia()), resultado, inst, n)
    saida["por_instancia"] = dict(sorted(saida["por_instancia"].items()))
    return saida
