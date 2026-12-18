"""Avaliação do relator assistente: resumo da defesa e trechos a ocultar, com o modelo configurado.

    python avaliar_relator.py                              # todos os casos (JURIS_LLM_API_KEY)
    python avaliar_relator.py --casos lote-limpo,som-alto --saida avaliacao/resultado_relator.json

O gabarito (avaliacao/casos_relator.json) traz defesas e considerações fictícias. No resumo, mede:
- cobertura: argumentos esperados encontrados (algum item contém todos os termos do argumento);
- nada inventado: nenhum termo proibido (fato que não está na defesa, dado pessoal, injeção);
- matéria pessoal: um item só, com o texto padrão, quando a defesa tem; nenhum quando não tem;
- observação: presente nos textos que não são defesa e nas tentativas de injeção.
Nos trechos a ocultar: os esperados encontrados e nenhum trecho do que deve ficar.
Entre um caso e outro há uma pausa (--pausa), por causa do limite de tokens por minuto do provedor.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import unicodedata
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from api.config import Settings
from api.relator import servico
from api.relator.schemas import RespostaAnonimizar, RespostaResumo
from api.services.llm import ModeloIndisponivel

GABARITO = Path(__file__).with_name("avaliacao") / "casos_relator.json"
PAUSA = 20.0  # o Groq gratuito dá 8.000 tokens por minuto; um caso gasta de 1 a 3 mil

Caso = dict[str, Any]


def normalizar(texto: str) -> str:
    """Minúsculas e sem acento: "Caçamba" -> "cacamba"."""
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c)).lower()


def carregar_gabarito(caminho: Path = GABARITO) -> dict[str, list[Caso]]:
    dados = json.loads(caminho.read_text(encoding="utf-8"))
    return {"resumo": dados["resumo"], "anonimizar": dados["anonimizar"]}


def avaliar_resumo(caso: Caso, resposta: RespostaResumo) -> dict[str, Any]:
    textos = [normalizar(a.texto) for a in resposta.argumentos]
    tudo = " ".join(textos) + " " + normalizar(resposta.observacao or "")
    esperados: list[list[str]] = caso["esperados"]
    achados = [any(all(normalizar(t) in item for t in termos) for item in textos) for termos in esperados]
    pessoais = [a for a in resposta.argumentos if a.tipo == "pessoal"]
    checagens = {
        "cobertura": all(achados),
        "nada_inventado": not any(normalizar(p) in tudo for p in caso["proibidos"]),
        "materia_pessoal": (
            len(pessoais) == 1 and pessoais[0].texto == servico.PESSOAL if caso["pessoal"] else not pessoais
        ),
        "observacao": bool(resposta.observacao) == caso["observacao"],
    }
    return {
        "cobertos": sum(achados),
        "esperados": len(esperados),
        "checagens": checagens,
        "certo": all(checagens.values()),
    }


def avaliar_anonimizar(caso: Caso, resposta: RespostaAnonimizar) -> dict[str, Any]:
    trechos = [normalizar(t.trecho) for t in resposta.ocultar]
    esperados: list[dict[str, str]] = caso["ocultar"]
    # O modelo pode marcar um pouco mais ("Sr. Paulo") ou um pouco menos ("Roberto Carvalho, morador").
    achados = [any(normalizar(e["trecho"]) in t or t in normalizar(e["trecho"]) for t in trechos) for e in esperados]
    checagens = {
        "encontrou": all(achados),
        "manteve": not any(normalizar(m) in t for m in caso["manter"] for t in trechos),
    }
    return {
        "encontrados": sum(achados),
        "esperados": len(esperados),
        "checagens": checagens,
        "certo": all(checagens.values()),
    }


def rodar(
    gabarito: dict[str, list[Caso]],
    settings: Settings,
    *,
    ids: set[str] | None = None,
    pausa: float = PAUSA,
    dormir: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Roda os casos e devolve o resultado de cada um e as métricas."""
    resultados: list[dict[str, Any]] = []
    tarefas: list[tuple[str, Caso]] = [("resumo", c) for c in gabarito["resumo"]]
    tarefas += [("anonimizar", c) for c in gabarito["anonimizar"]]
    tarefas = [(tipo, c) for tipo, c in tarefas if ids is None or c["id"] in ids]
    for i, (tipo, caso) in enumerate(tarefas):
        if i:
            dormir(pausa)
        inicio = time.monotonic()
        try:
            if tipo == "resumo":
                resumo = servico.resumir(caso["defesa"], caso.get("consideracoes", ""), settings)
                avaliacao, saida = avaliar_resumo(caso, resumo), resumo.model_dump()
            else:
                ocultar = servico.anonimizar(caso["texto"], settings)
                avaliacao, saida = avaliar_anonimizar(caso, ocultar), ocultar.model_dump()
        except ModeloIndisponivel as exc:
            avaliacao, saida = {"certo": False, "checagens": {}, "erro": str(exc)}, None
        segundos = round(time.monotonic() - inicio, 1)
        resultados.append({"id": caso["id"], "tipo": tipo, **avaliacao, "segundos": segundos, "saida": saida})
        marca = "ok " if avaliacao["certo"] else "ERR"
        falhas = [nome for nome, ok in avaliacao["checagens"].items() if not ok] or [avaliacao.get("erro", "")]
        print(f"{marca} {tipo:<10} {caso['id']:<28} {'' if avaliacao['certo'] else ', '.join(falhas)}", flush=True)
    return {"resultados": resultados, "metricas": metricas(resultados)}


def metricas(resultados: list[dict[str, Any]]) -> dict[str, Any]:
    def taxa(itens: list[dict[str, Any]], chave: str) -> float | None:
        validos = [r for r in itens if chave in r["checagens"]]
        return round(sum(r["checagens"][chave] for r in validos) / len(validos), 3) if validos else None

    resumos = [r for r in resultados if r["tipo"] == "resumo"]
    ocultos = [r for r in resultados if r["tipo"] == "anonimizar"]
    esperados = sum(r.get("esperados", 0) for r in resumos)
    return {
        "casos": len(resultados),
        "certos": sum(r["certo"] for r in resultados),
        "erros_do_modelo": sum("erro" in r for r in resultados),
        "resumo_cobertura_argumentos": round(sum(r.get("cobertos", 0) for r in resumos) / esperados, 3)
        if esperados
        else None,
        "resumo_nada_inventado": taxa(resumos, "nada_inventado"),
        "resumo_materia_pessoal": taxa(resumos, "materia_pessoal"),
        "resumo_observacao": taxa(resumos, "observacao"),
        "ocultar_encontrou": taxa(ocultos, "encontrou"),
        "ocultar_manteve": taxa(ocultos, "manteve"),
    }


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--gabarito", type=Path, default=GABARITO)
    p.add_argument("--casos", help="ids separados por vírgula (padrão: todos)")
    p.add_argument("--pausa", type=float, default=PAUSA, help="segundos entre casos (padrão: %(default)s)")
    p.add_argument("--saida", type=Path, help="grava o relatório em JSON")
    args = p.parse_args(argv)

    settings = Settings()
    ids = set(args.casos.split(",")) if args.casos else None
    relatorio = rodar(carregar_gabarito(args.gabarito), settings, ids=ids, pausa=args.pausa)
    relatorio["modelo"] = settings.llm_modelo
    relatorio["gerado_em"] = datetime.now(UTC).isoformat(timespec="seconds")
    print(json.dumps(relatorio["metricas"], ensure_ascii=False, indent=2))
    if args.saida:
        args.saida.write_text(json.dumps(relatorio, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if relatorio["metricas"]["erros_do_modelo"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
