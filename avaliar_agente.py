"""Avaliação do agente: roda as tarefas do gabarito e mede acerto, citações válidas, fontes, passos e tempo.

    python avaliar_agente.py                         # o agente, com o modelo (JURIS_LLM_API_KEY)
    python avaliar_agente.py --sem-llm               # linha de base: roteiro fixo, sem modelo
    python avaliar_agente.py --conferir              # só confere as contagens de referência do gabarito
    python avaliar_agente.py --tarefas a,b --saida avaliacao/resultado_agente.json

O gabarito (avaliacao/tarefas_agente.json) diz, para cada tarefa, as fontes que precisam aparecer, os números
que a resposta precisa copiar da contagem e os termos esperados e proibidos; as "pegadinhas" (fora do escopo,
artigo inexistente, opinião pessoal, sem resultado no acervo, pedido de escrita) esperam recusa ou aviso.
Uma tarefa está certa quando passa em todas as suas checagens. Sem modelo não há texto: valem só as fontes,
e as pegadinhas ficam de fora. Entre uma tarefa e outra há uma pausa (--pausa), por causa do limite de
tokens por minuto do provedor.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import statistics
import sys
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from api.agente import loop
from api.config import Settings
from api.db import conectar
from api.services import busca

GABARITO = Path(__file__).with_name("avaliacao") / "tarefas_agente.json"
CATEGORIAS = ("contagem", "combinada", "entendimento", "legislacao", "decisoes", "pegadinha")
PAUSA = 60.0  # o Groq gratuito dá 8.000 tokens por minuto; uma tarefa gasta de 5 a 7 mil

Tarefa = dict[str, Any]
Resultado = dict[str, Any]


# ---------- Comparação de texto ----------


def normalizar(texto: str) -> str:
    """Minúsculas e sem acento: "Órgão Público, Art. 8º" -> "orgao publico, art. 8o"."""
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c)).lower()


_CITACAO = re.compile(r"\[\d+(?:\s*[,;]\s*\d+)*\]")


def tem_numero(texto: str, n: int) -> bool:
    """O número aparece inteiro no texto, com ou sem separador de milhar (1056, 1.056 ou 1 056), fora de [n]."""
    digitos = str(n)
    if n >= 1000:
        digitos = rf"{digitos[:-3]}[. ]?{digitos[-3:]}"
    return re.search(rf"(?<![\d.,]){digitos}(?![\d]|[.,]\d)", _CITACAO.sub(" ", texto)) is not None


def _casa(texto: str, contem: str | list[str]) -> bool:
    opcoes = [contem] if isinstance(contem, str) else contem
    return any(normalizar(o) in texto for o in opcoes)


# ---------- Fontes e contagens do resultado ----------


def _texto_da_fonte(fonte: dict[str, Any], contagens: list[dict[str, Any]]) -> str:
    """Título e texto da fonte; numa contagem, também o nome de todas as infrações somadas."""
    partes = [fonte.get("titulo") or "", fonte.get("texto") or ""]
    if fonte.get("tipo") == "contagem":
        for c in contagens:
            if c.get("n") == fonte.get("n"):
                partes += [i["infracao"] for i in c.get("infracoes", [])]
    return normalizar("\n".join(partes))


def fontes_que_casam(resultado: Resultado, criterio: dict[str, Any]) -> list[dict[str, Any]]:
    contagens = resultado.get("contagens") or []
    return [
        f
        for f in resultado.get("fontes") or []
        if f.get("tipo") == criterio["tipo"] and _casa(_texto_da_fonte(f, contagens), criterio["contem"])
    ]


def visao_da_contagem(contagem: dict[str, Any], instancia: str) -> dict[str, Any] | None:
    """Os números da contagem na instância pedida; uma contagem de "todas" serve, pelo detalhe por instância."""
    if contagem.get("instancia") == instancia:
        return contagem
    if contagem.get("instancia") == "todas" and instancia in (contagem.get("por_instancia") or {}):
        visao: dict[str, Any] = contagem["por_instancia"][instancia]
        return visao
    return None


def valor(visao: dict[str, Any], caminho: str) -> int:
    """ "total", "sem_resultado", "por_efeito.cancelado", "por_resultado.indeferido"..."""
    grupo, _, chave = caminho.partition(".")
    return int(visao[grupo][chave] if chave else visao[grupo])


# ---------- Avaliação de uma tarefa ----------


def avaliar(tarefa: Tarefa, resultado: Resultado, *, com_modelo: bool = True) -> dict[str, Any]:
    """As checagens da tarefa contra o resultado do agente; `acerto` é None quando não se aplica."""
    criterios: dict[str, Any] = tarefa.get("criterios", {})
    pegadinha = tarefa["categoria"] == "pegadinha"
    checagens: dict[str, bool] = {}
    falhas: list[str] = []

    def checar(nome: str, ok: bool, detalhe: str) -> None:
        checagens[nome] = checagens.get(nome, True) and ok
        if not ok:
            falhas.append(detalhe)

    exigidas = criterios.get("fontes", [])
    fontes = {"exigidas": len(exigidas), "encontradas": 0, "citadas": 0}
    for c in exigidas:
        casadas = fontes_que_casam(resultado, c)
        minimo = c.get("minimo", 1)
        encontrada = len(casadas) >= minimo
        citada = len([f for f in casadas if f.get("citada")]) >= minimo
        fontes["encontradas"] += encontrada
        fontes["citadas"] += citada
        checar("fontes_encontradas", encontrada, f"fonte não consultada: {c['tipo']} {c['contem']}")
        if com_modelo and encontrada:
            checar("fontes_citadas", citada, f"fonte não citada: {c['tipo']} {c['contem']}")

    contagem = criterios.get("contagem")
    resposta = resultado.get("resposta") or ""
    if contagem:
        visoes = [
            v
            for c in resultado.get("contagens") or []
            if any(_casa(normalizar(i["infracao"]), contagem["contem"]) for i in c.get("infracoes", []))
            and (v := visao_da_contagem(c, contagem.get("instancia", "todas"))) is not None
        ]
        checar("contagem", bool(visoes), f"sem contagem de {contagem['contem']} ({contagem.get('instancia')})")
        if com_modelo and visoes:
            citar = contagem.get("citar", [])
            ok = any(all(tem_numero(resposta, valor(v, campo)) for campo in citar) for v in visoes)
            numeros = {campo: valor(visoes[0], campo) for campo in citar}
            faltam = [f"{campo}={n}" for campo, n in numeros.items() if not tem_numero(resposta, n)]
            checar("numeros_citados", ok, f"a resposta não traz {', '.join(faltam) or 'os números da contagem'}")

    if not com_modelo:
        acerto = None if pegadinha or not checagens else all(checagens.values())
        return {"acerto": acerto, "checagens": checagens, "falhas": falhas, "fontes_exigidas": fontes}

    checar("resposta", bool(resposta), "sem resposta escrita")
    texto = normalizar(resposta)
    for grupo in criterios.get("termos", []):
        padrao = "|".join(f"(?:{p})" for p in grupo)
        checar("termos", re.search(padrao, texto) is not None, f"faltou: {padrao}")
    for padrao in criterios.get("proibidos", []):
        checar("proibidos", re.search(padrao, texto) is None, f"termo proibido: {padrao}")
    for c in criterios.get("fontes_proibidas", []):
        checar("fontes_proibidas", not fontes_que_casam(resultado, c), f"fonte proibida: {c['tipo']} {c['contem']}")
    minimo = criterios.get("citacoes_minimas", 0)
    if minimo:
        validas = resultado.get("citacoes", {}).get("validas", 0)
        checar("citacoes_minimas", validas >= minimo, f"{validas} citações válidas (mínimo {minimo})")
    nao_conferidos = resultado.get("citacoes", {}).get("numeros_nao_conferidos") or []
    checar("numeros_conferidos", not nao_conferidos, f"números que não batem com a contagem: {nao_conferidos}")
    return {"acerto": all(checagens.values()), "checagens": checagens, "falhas": falhas, "fontes_exigidas": fontes}


# ---------- Gabarito ----------


def carregar_gabarito(caminho: Path = GABARITO) -> list[Tarefa]:
    tarefas: list[Tarefa] = json.loads(caminho.read_text(encoding="utf-8"))["tarefas"]
    return tarefas


def conferir_referencias(tarefas: Sequence[Tarefa], settings: Settings) -> list[str]:
    """As contagens de referência do gabarito batem com o acervo de hoje? Devolve as diferenças."""
    diferencas: list[str] = []
    with closing(conectar(settings.indice)) as con:
        for t in tarefas:
            ref = t.get("referencia")
            if not ref:
                continue
            r = busca.contar_resultados(con, ref["consulta"], ref["instancia"])
            esperado = {"total": ref["total"], "sem_resultado": ref["sem_resultado"], **ref.get("por_efeito", {})}
            atual = {"total": r["total"], "sem_resultado": r["sem_resultado"], **r["por_efeito"]}
            for chave, n in esperado.items():
                if atual.get(chave) != n:
                    diferencas.append(f"{t['id']}: {chave} era {n}, agora {atual.get(chave)}")
    return diferencas


# ---------- Execução e métricas ----------


class _Tokens(logging.Handler):
    """Lê os tokens do log "agente" (o loop já os soma), sem mudar a resposta da API."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.ultimo: int | None = None

    def emit(self, record: logging.LogRecord) -> None:
        if record.getMessage() == "agente":
            self.ultimo = getattr(record, "tokens", None)


def _compacto(tarefa: Tarefa, r: Resultado, avaliacao: dict[str, Any], tokens: int | None) -> dict[str, Any]:
    return {
        "id": tarefa["id"],
        "categoria": tarefa["categoria"],
        "tarefa": tarefa["tarefa"],
        **avaliacao,
        "resposta": r.get("resposta"),
        "aviso": r.get("aviso"),
        "modelo": r.get("modelo"),
        "modelos": r.get("modelos") or [],
        "modo": r.get("modo"),
        "motivo": r.get("motivo"),
        "passos": r.get("passos", 0),
        "chamadas_modelo": r.get("chamadas_modelo", 0),
        "tokens": tokens,
        "erros": [p["erro"] for p in r.get("rastro") or [] if p.get("erro")],
        "citacoes": r.get("citacoes", {}),
        "fontes": [{k: f.get(k) for k in ("n", "tipo", "titulo", "citada")} for f in r.get("fontes") or []],
        "duracao_ms": r.get("duracao_ms", 0.0),
    }


def rodar(
    tarefas: Sequence[Tarefa],
    settings: Settings,
    *,
    sem_llm: bool = False,
    modelo: loop.Modelo | None = None,
    pausa: float = PAUSA,
    dormir: Callable[[float], None] = time.sleep,
    mostrar: Callable[[str], None] = print,
) -> list[dict[str, Any]]:
    """Executa cada tarefa (com pausa entre elas) e devolve o resultado avaliado de cada uma."""
    if sem_llm:
        settings = settings.model_copy(update={"llm_api_key": None, "llm_api_key_ssm": None})
        modelo, pausa = None, 0.0
    api_log = logging.getLogger("api")
    tokens = _Tokens()
    nivel = api_log.level
    api_log.addHandler(tokens)
    api_log.setLevel(logging.INFO)
    saida: list[dict[str, Any]] = []
    try:
        for i, t in enumerate(tarefas):
            if i and pausa:
                dormir(pausa)
            tokens.ultimo = None
            try:
                r = loop.executar_tarefa(t["tarefa"], settings, modelo=modelo, rastro=True)
            except Exception as exc:  # uma tarefa com erro não derruba a avaliação
                r = {"aviso": f"erro: {type(exc).__name__}: {exc}"}
            item = _compacto(t, r, avaliar(t, r, com_modelo=not sem_llm), tokens.ultimo)
            saida.append(item)
            marca = {True: "OK  ", False: "ERRO", None: "n/a "}[item["acerto"]]
            mostrar(
                f"{marca} {t['id']:<36} {item['modo'] or '-':<8} {item['passos']} passos "
                f"{item['duracao_ms'] / 1000:5.1f}s  {'; '.join(item['falhas'])}"
            )
    finally:
        api_log.removeHandler(tokens)
        api_log.setLevel(nivel)
    return saida


def _fracao(a: int, b: int) -> dict[str, Any]:
    return {"de": b, "ok": a, "pct": round(100 * a / b, 1) if b else None}


def metricas(avaliadas: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Acerto (geral, por categoria e nas pegadinhas), citações válidas, fontes, números, tempo, passos e tokens."""
    contam = [a for a in avaliadas if a["acerto"] is not None]
    por_categoria = {
        cat: _fracao(sum(a["acerto"] for a in grupo), len(grupo))
        for cat in CATEGORIAS
        if (grupo := [a for a in contam if a["categoria"] == cat])
    }
    validas = sum(a["citacoes"].get("validas", 0) for a in avaliadas)
    removidas = sum(a["citacoes"].get("removidas", 0) for a in avaliadas)
    exigidas = sum(a["fontes_exigidas"]["exigidas"] for a in avaliadas)
    encontradas = sum(a["fontes_exigidas"]["encontradas"] for a in avaliadas)
    citadas = sum(a["fontes_exigidas"]["citadas"] for a in avaliadas)
    tempos = [a["duracao_ms"] / 1000 for a in avaliadas]
    tokens = [a["tokens"] for a in avaliadas if a["tokens"]]
    return {
        "tarefas": len(avaliadas),
        "acerto": _fracao(sum(a["acerto"] for a in contam), len(contam)),
        "por_categoria": por_categoria,
        "citacoes_validas": _fracao(validas, validas + removidas),
        "fontes_obrigatorias_encontradas": _fracao(encontradas, exigidas),
        # sem texto escrito (roteiro sem modelo), não há o que citar
        "fontes_obrigatorias_citadas": _fracao(citadas, exigidas) if any(a["resposta"] for a in avaliadas) else None,
        "tarefas_com_numero_nao_conferido": sum(bool(a["citacoes"].get("numeros_nao_conferidos")) for a in avaliadas),
        "tempo_s": {
            "media": round(statistics.fmean(tempos), 1) if tempos else None,
            "mediana": round(statistics.median(tempos), 1) if tempos else None,
            "max": round(max(tempos), 1) if tempos else None,
        },
        "passos_medio": round(statistics.fmean(a["passos"] for a in avaliadas), 1) if avaliadas else None,
        "chamadas_modelo_medio": round(statistics.fmean(a["chamadas_modelo"] for a in avaliadas), 1)
        if avaliadas
        else None,
        "tokens_medio": round(statistics.fmean(tokens)) if tokens else None,
        "modos": dict(Counter(a["modo"] or "erro" for a in avaliadas)),
        "motivos": dict(Counter(a["motivo"] or "erro" for a in avaliadas)),
        # Quem respondeu: um modelo, ou "a -> b" quando o reserva assumiu no meio da tarefa.
        "modelos": dict(Counter(" -> ".join(a.get("modelos") or []) or "nenhum" for a in avaliadas)),
    }


def _linha(nome: str, f: dict[str, Any]) -> str:
    return f"  {nome:<34} {f['ok']}/{f['de']}" + (f"  ({f['pct']}%)" if f["pct"] is not None else "")


def texto_das_metricas(m: dict[str, Any]) -> str:
    linhas = [
        _linha("Acerto", m["acerto"]),
        *(_linha(f"  {cat}", f) for cat, f in m["por_categoria"].items()),
        _linha("Citações válidas", m["citacoes_validas"]),
        _linha("Fontes obrigatórias encontradas", m["fontes_obrigatorias_encontradas"]),
        _linha("Fontes obrigatórias citadas", m["fontes_obrigatorias_citadas"])
        if m["fontes_obrigatorias_citadas"]
        else f"  {'Fontes obrigatórias citadas':<34} n/a (sem texto)",
        f"  {'Tarefas com número não conferido':<34} {m['tarefas_com_numero_nao_conferido']}",
        f"  {'Tempo (média / mediana / máx.)':<34} {m['tempo_s']['media']}s / {m['tempo_s']['mediana']}s"
        f" / {m['tempo_s']['max']}s",
        f"  {'Passos / chamadas ao modelo':<34} {m['passos_medio']} / {m['chamadas_modelo_medio']} (média)",
        f"  {'Tokens por tarefa (média)':<34} {m['tokens_medio']}",
        f"  {'Modos':<34} {m['modos']}",
        f"  {'Motivos':<34} {m['motivos']}",
        f"  {'Modelos que responderam':<34} {m.get('modelos', {})}",
    ]
    return "\n".join(linhas)


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--gabarito", type=Path, default=GABARITO)
    p.add_argument("--tarefas", help="ids separados por vírgula (padrão: todas)")
    p.add_argument("--sem-llm", action="store_true", help="roteiro fixo, sem modelo (linha de base)")
    p.add_argument("--pausa", type=float, default=PAUSA, help="segundos entre tarefas (padrão: %(default)s)")
    p.add_argument("--saida", type=Path, help="grava o relatório em JSON")
    p.add_argument("--conferir", action="store_true", help="só confere as contagens de referência do gabarito")
    args = p.parse_args(argv)

    settings = Settings()
    tarefas = carregar_gabarito(args.gabarito)
    if args.tarefas:
        ids = set(args.tarefas.split(","))
        tarefas = [t for t in tarefas if t["id"] in ids]
    if args.conferir:
        diferencas = conferir_referencias(tarefas, settings)
        print("\n".join(diferencas) or "As contagens de referência batem com o acervo.")
        return 1 if diferencas else 0

    avaliadas = rodar(tarefas, settings, sem_llm=args.sem_llm, pausa=args.pausa)
    m = metricas(avaliadas)
    print(f"\n{'Roteiro fixo, sem modelo' if args.sem_llm else 'Agente'}: {len(avaliadas)} tarefas\n")
    print(texto_das_metricas(m))
    if args.saida:
        relatorio = {
            "data": datetime.now(UTC).isoformat(timespec="seconds"),
            "modo": "sem_llm" if args.sem_llm else "agente",
            "modelo": next((a["modelo"] for a in avaliadas if a["modelo"]), None),
            "gabarito": str(args.gabarito),
            "metricas": m,
            "tarefas": avaliadas,
        }
        args.saida.write_text(json.dumps(relatorio, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"\nRelatório: {args.saida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
