"""Avaliação do mérito sugerido, contra o que as Juntas realmente decidiram (acervo público).

    python avaliar_merito.py                                   # só a contagem, todos os votos, sem custo
    python avaliar_merito.py --com-ia 40 --saida avaliacao/resultado_merito.json

Cada voto da tabela `merito` vira um caso: a defesa dele é a entrada e o desfecho (cancelou o auto?
prorrogou o prazo?) é o gabarito. O próprio voto sai da base de precedentes (`excluir`), para o
caso não se ver na resposta. Prazo e cancelamento são medidos em separado.

Sem modelo, compara três regras em todos os casos:
- sempre negar (o desfecho mais comum);
- a maioria dos votos da mesma infração e tipo de auto;
- a maioria dos votos que, além disso, trataram do mesmo tipo de argumento (a tendência da API).

Com --com-ia N, roda a rota de fundamentos completa (com o modelo) numa amostra de N casos, metade
acolhidos e metade não, com as considerações fiscais do próprio voto, e mede o acerto da decisão
sugerida, as divergências da maioria e as citações de lei ou decreto que não aparecem nas fontes.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sqlite3
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from api.config import Settings
from api.relator import merito
from api.relator.acervo_merito import chave_infracao
from api.relator.argumentos import normalizar
from api.relator.schemas import Alvo, Pedido, PedidoFundamentos

PAUSA = 45.0  # o Groq gratuito dá 8.000 tokens por minuto; um caso gasta de 3 a 5 mil
_NORMA = re.compile(r"\b(lei|decreto)\s+(?:municipal\s+)?(?:n[º°o.]*\s*)?(\d[\d.]*(?:/\d+)?)", re.I)


@dataclass(frozen=True, slots=True)
class Caso:
    file_id: str
    pedido: Pedido
    infracao: str
    tipos: list[str]
    desfechos: dict[Alvo, bool]
    defesa: str
    consideracoes: str


def carregar_casos(con: sqlite3.Connection) -> list[Caso]:
    casos: list[Caso] = []
    linhas = con.execute(
        """SELECT m.file_id, m.pedido, m.infracao AS chave, m.tipos, m.cancelou, m.prorrogou, m.defesa,
                  m.consideracoes
             FROM merito m JOIN votos v ON v.file_id = m.file_id ORDER BY m.file_id"""
    ).fetchall()
    for linha in linhas:
        autos = con.execute("SELECT infracao FROM autos WHERE voto_file_id = ?", (linha["file_id"],)).fetchall()
        auto = next((a for a in autos if chave_infracao(a["infracao"] or "") == linha["chave"]), None)
        if auto is None:
            continue
        desfechos: dict[Alvo, bool] = {}
        if linha["cancelou"] is not None:
            desfechos["cancelamento"] = bool(linha["cancelou"])
        if linha["prorrogou"] is not None:
            desfechos["prazo"] = bool(linha["prorrogou"])
        casos.append(
            Caso(
                file_id=linha["file_id"],
                pedido=linha["pedido"],
                infracao=auto["infracao"],
                tipos=linha["tipos"].split(),
                desfechos=desfechos,
                defesa=linha["defesa"],
                consideracoes=linha["consideracoes"],
            )
        )
    return casos


def _taxas(acertos: list[tuple[bool, bool]]) -> dict[str, float | int]:
    """Acerto, e precisão e revocação de "acolher", a partir de pares (previsto, real)."""
    n = len(acertos)
    vp = sum(p and r for p, r in acertos)
    previstos = sum(p for p, _ in acertos)
    reais = sum(r for _, r in acertos)
    return {
        "casos": n,
        "acerto": round(sum(p == r for p, r in acertos) / n, 3) if n else 0.0,
        "acolher_precisao": round(vp / previstos, 3) if previstos else 0.0,
        "acolher_revocacao": round(vp / reais, 3) if reais else 0.0,
    }


def avaliar_contagem(con: sqlite3.Connection, casos: list[Caso]) -> dict[str, Any]:
    """As três regras sem modelo, por alvo, em todos os casos."""
    relatorio: dict[str, Any] = {}
    for alvo in ("cancelamento", "prazo"):
        sempre_nao: list[tuple[bool, bool]] = []
        infracao: list[tuple[bool, bool]] = []
        argumento: list[tuple[bool, bool]] = []
        parecidos: list[tuple[bool, bool]] = []
        for caso in casos:
            if alvo not in caso.desfechos:
                continue
            real = caso.desfechos[alvo]
            base = merito.base_para(con, alvo, caso.pedido, chave_infracao(caso.infracao), caso.file_id)
            total, acolhidos = merito.contar_argumento(con, base, [])[2:]
            sempre_nao.append((False, real))
            infracao.append((acolhidos * 2 > total, real))
            total, acolhidos = merito.contar_argumento(con, base, caso.tipos)[2:]
            argumento.append((acolhidos * 2 > total, real))
            n, sim = merito.semelhantes(con, base, caso.defesa, caso.consideracoes)
            parecidos.append((sim * 2 > n if n >= merito.MIN_PRECEDENTES else acolhidos * 2 > total, real))
        relatorio[alvo] = {
            "taxa_acolhidos": round(sum(r for _, r in sempre_nao) / len(sempre_nao), 3) if sempre_nao else 0.0,
            "sempre_negar": _taxas(sempre_nao),
            "maioria_da_infracao": _taxas(infracao),
            "maioria_do_argumento": _taxas(argumento),
            "maioria_dos_semelhantes": _taxas(parecidos),
        }
    return relatorio


def amostra(casos: list[Caso], n: int, semente: int = 7) -> list[Caso]:
    """N casos com um só pedido, metade acolhidos e metade não, alternando prazo e cancelamento."""
    simples = [c for c in casos if c.pedido != "ambos" and len(c.desfechos) == 1 and len(c.defesa) >= 40]
    sorteio = random.Random(semente)
    grupos: dict[tuple[str, bool], list[Caso]] = {}
    for caso in simples:
        ((alvo, real),) = caso.desfechos.items()
        grupos.setdefault((alvo, real), []).append(caso)
    for lista in grupos.values():
        sorteio.shuffle(lista)
    escolhidos: list[Caso] = []
    chaves = [("cancelamento", True), ("cancelamento", False), ("prazo", True), ("prazo", False)]
    while len(escolhidos) < n and any(grupos.get(k) for k in chaves):
        for chave in chaves:
            if grupos.get(chave) and len(escolhidos) < n:
                escolhidos.append(grupos[chave].pop())
    return escolhidos


def normas_sem_fonte(paragrafo: str, material: str) -> list[str]:
    """Leis e decretos citados no parágrafo que não aparecem no material enviado."""
    base = re.sub(r"[.\s]", "", normalizar(material))
    citadas = [f"{tipo} {numero}" for tipo, numero in _NORMA.findall(paragrafo)]
    return [c for c in citadas if re.sub(r"[.\s]", "", c.split(" ", 1)[1]) not in base]


def avaliar_com_ia(con: sqlite3.Connection, settings: Settings, casos: list[Caso], pausa: float) -> dict[str, Any]:
    resultados: list[dict[str, Any]] = []
    for i, caso in enumerate(casos):
        if i:
            time.sleep(pausa)
        ((alvo, real),) = caso.desfechos.items()
        pedido = PedidoFundamentos(
            infracao=caso.infracao,
            pedido=caso.pedido,
            argumentos=[caso.defesa[:1500]],
            consideracoes=caso.consideracoes[:3000],
        )
        inicio = time.monotonic()
        resposta = merito.fundamentar(con, settings, pedido, excluir=caso.file_id)
        fundamento = resposta.fundamentos[0]
        material = " ".join([caso.defesa, caso.consideracoes, *(f.trecho for f in fundamento.fontes)])
        resultados.append(
            {
                "file_id": caso.file_id,
                "alvo": alvo,
                "real": real,
                "tendencia": fundamento.tendencia == "acolher",
                "decisao": fundamento.decisao == "acolher",
                "diverge": fundamento.diverge,
                "precedentes": fundamento.precedentes,
                "sem_paragrafo": not fundamento.paragrafo,
                "normas_sem_fonte": normas_sem_fonte(fundamento.paragrafo, material),
                "sem_modelo": resposta.aviso is not None,
                "segundos": round(time.monotonic() - inicio, 1),
            }
        )
        print(f"{i + 1}/{len(casos)} {caso.file_id} {alvo} real={real} decisao={resultados[-1]['decisao']}", flush=True)
    validos = [r for r in resultados if not r["sem_modelo"]]
    divergentes = [r for r in validos if r["diverge"]]
    return {
        "metricas": {
            "casos": len(resultados),
            "sem_modelo": len(resultados) - len(validos),
            "decisao_da_ia": _taxas([(r["decisao"], r["real"]) for r in validos]),
            "tendencia_sem_ia": _taxas([(r["tendencia"], r["real"]) for r in validos]),
            "divergencias": len(divergentes),
            "divergencias_certas": sum(r["decisao"] == r["real"] for r in divergentes),
            "sem_paragrafo": sum(r["sem_paragrafo"] for r in validos),
            "paragrafos_com_norma_sem_fonte": sum(bool(r["normas_sem_fonte"]) for r in validos),
        },
        "resultados": resultados,
    }


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--com-ia", type=int, default=0, metavar="N", help="casos avaliados com o modelo (padrão: 0)")
    p.add_argument("--pausa", type=float, default=PAUSA, help="segundos entre casos com o modelo")
    p.add_argument("--semente", type=int, default=7)
    p.add_argument("--saida", type=Path, help="grava o relatório em JSON")
    args = p.parse_args(argv)

    settings = Settings()
    con = sqlite3.connect(f"file:{settings.indice}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    casos = carregar_casos(con)
    relatorio: dict[str, Any] = {"contagem": avaliar_contagem(con, casos)}
    print(json.dumps(relatorio["contagem"], ensure_ascii=False, indent=2))
    if args.com_ia:
        relatorio["com_ia"] = avaliar_com_ia(con, settings, amostra(casos, args.com_ia, args.semente), args.pausa)
        relatorio["modelo"] = settings.llm_modelo
        print(json.dumps(relatorio["com_ia"]["metricas"], ensure_ascii=False, indent=2))
    relatorio["gerado_em"] = datetime.now(UTC).isoformat(timespec="seconds")
    if args.saida:
        args.saida.write_text(json.dumps(relatorio, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
