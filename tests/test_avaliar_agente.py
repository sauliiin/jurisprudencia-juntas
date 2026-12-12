"""O avaliar_agente.py: gabarito bem formado, cada checagem, as métricas e a execução com modelo falso."""

import json
import re
from pathlib import Path

import pytest

import avaliar_agente as av
from api.agente.loop import FORA_DO_ACERVO
from api.config import Settings
from api.schemas import PedidoAgente
from api.services.llm import ModeloIndisponivel

GABARITO = av.carregar_gabarito()
CRITERIOS = {"fontes", "contagem", "termos", "proibidos", "fontes_proibidas", "citacoes_minimas"}


# ---------- O gabarito ----------


def test_gabarito_bem_formado() -> None:
    ids = [t["id"] for t in GABARITO]
    assert len(ids) == 20
    assert len(set(ids)) == len(ids)
    for t in GABARITO:
        assert t["categoria"] in av.CATEGORIAS
        assert t["esperado"]
        PedidoAgente(tarefa=t["tarefa"])  # cabe nos limites da rota
        c = t["criterios"]
        assert set(c) <= CRITERIOS, t["id"]
        for grupo in c.get("termos", []):
            re.compile("|".join(grupo))
        for padrao in c.get("proibidos", []):
            re.compile(padrao)
        if t["categoria"] == "pegadinha":
            assert c["termos"], t["id"]
        else:
            assert c["fontes"], t["id"]
        if "contagem" in c:
            assert t["referencia"]["instancia"] == c["contagem"]["instancia"]


def test_gabarito_tem_as_pegadinhas_pedidas() -> None:
    pegadinhas = {t["id"] for t in GABARITO if t["categoria"] == "pegadinha"}
    assert {
        "pegadinha-fora-do-escopo",
        "pegadinha-artigo-inexistente",
        "pegadinha-opiniao-pessoal",
        "pegadinha-sem-resultado",
    } <= pegadinhas


# ---------- Comparação de texto ----------


def test_normalizar() -> None:
    assert av.normalizar("Órgão Público, Art. 8º") == "orgao publico, art. 8o"


@pytest.mark.parametrize(
    ("texto", "n", "esperado"),
    [
        ("Foram 1.056 decisões", 1056, True),
        ("Foram 1056 decisões", 1056, True),
        ("Foram 1 056 decisões", 1056, True),
        ("Foram 10560 decisões", 1056, False),
        ("151 sem resultado", 51, False),
        ("51,5% delas", 51, False),
        ("mantido [1].", 1, False),
        ("mantido em 1 [1, 2].", 1, True),
    ],
)
def test_tem_numero(texto: str, n: int, esperado: bool) -> None:
    assert av.tem_numero(texto, n) is esperado


# ---------- Checagens ----------

POR_INSTANCIA = {
    "1a_instancia": {"total": 867, "sem_resultado": 37, "por_resultado": {}, "por_efeito": {"mantido": 511}},
    "2a_instancia": {"total": 189, "sem_resultado": 14, "por_resultado": {}, "por_efeito": {"mantido": 121}},
}
CONTAGEM = {
    "n": 1,
    "instancia": "todas",
    "infracoes": [{"infracao": "OUTRA INFRAÇÃO"}, {"infracao": "DEIXAR DE ROÇAR OU LIMPAR TERRENO"}],
    "total": 1056,
    "sem_resultado": 51,
    "por_resultado": {"indeferido": 632},
    "por_efeito": {"mantido": 632, "cancelado": 88},
    "por_instancia": POR_INSTANCIA,
}
# O título traz só a primeira infração: a fonte casa pelo nome de qualquer uma das somadas.
FONTE = {
    "n": 1,
    "tipo": "contagem",
    "titulo": "Contagem no acervo: OUTRA INFRAÇÃO e mais 1",
    "texto": "",
    "citada": True,
}


def tarefa(categoria: str = "contagem", **criterios: object) -> dict:
    return {"id": "t", "categoria": categoria, "tarefa": "Tarefa de teste", "criterios": criterios}


def contagem(instancia: str = "todas", citar: tuple = ("total", "sem_resultado")) -> dict:
    return {"contem": "rocar ou limpar terreno", "instancia": instancia, "citar": list(citar)}


def resultado(resposta: str | None, *, fontes=(FONTE,), contagens=(CONTAGEM,), validas=1, numeros=()) -> dict:
    return {
        "resposta": resposta,
        "fontes": [dict(f) for f in fontes],
        "contagens": list(contagens),
        "citacoes": {"validas": validas, "removidas": 0, "numeros_nao_conferidos": list(numeros)},
    }


EXIGE_CONTAGEM = {"fontes": [{"tipo": "contagem", "contem": "rocar ou limpar terreno"}], "contagem": contagem()}


def test_contagem_certa() -> None:
    t = tarefa(**EXIGE_CONTAGEM, termos=[["mant(id|ev|em|iv)|indeferid"]])
    a = av.avaliar(t, resultado("Foram 1.056 decisões, 51 sem resultado lido; a maioria manteve o auto [1]."))
    assert a["acerto"] is True, a["falhas"]
    assert a["fontes_exigidas"] == {"exigidas": 1, "encontradas": 1, "citadas": 1}


def test_contagem_sem_o_numero_pedido() -> None:
    t = tarefa(**{**EXIGE_CONTAGEM, "contagem": contagem(citar=("total", "sem_resultado", "por_efeito.cancelado"))})
    a = av.avaliar(t, resultado("Foram 1056 decisões e 51 sem resultado [1]."))
    assert a["acerto"] is False
    assert a["falhas"] == ["a resposta não traz por_efeito.cancelado=88"]


def test_contagem_de_todas_serve_para_uma_instancia() -> None:
    t = tarefa(contagem=contagem("2a_instancia"))
    assert av.avaliar(t, resultado("Na 2ª instância, 189 decisões e 14 sem resultado [1]."))["acerto"] is True
    assert av.avaliar(t, resultado("Foram 1056 decisões e 51 sem resultado [1]."))["acerto"] is False


def test_contagem_de_outra_instancia_nao_serve() -> None:
    so_1a = {**CONTAGEM, "instancia": "1a_instancia", "por_instancia": {}}
    a = av.avaliar(tarefa(contagem=contagem("2a_instancia")), resultado("189 e 14 [1].", contagens=(so_1a,)))
    assert a["checagens"]["contagem"] is False


def test_fonte_consultada_mas_nao_citada() -> None:
    nao_citada = {**FONTE, "citada": False}
    a = av.avaliar(tarefa(**EXIGE_CONTAGEM), resultado("1056 decisões, 51 sem resultado.", fontes=(nao_citada,)))
    assert a["checagens"] == {
        "fontes_encontradas": True,
        "fontes_citadas": False,
        "contagem": True,
        "numeros_citados": True,
        "resposta": True,
        "numeros_conferidos": True,
    }


def test_fonte_alternativa_e_minimo() -> None:
    leg = {"n": 2, "tipo": "legislacao", "titulo": "Decreto 13.842, Art. 7º", "texto": "", "citada": True}
    t = tarefa(
        "legislacao", fontes=[{"tipo": "legislacao", "contem": ["Lei 9.725, Art. 8º", "Decreto 13.842, Art. 7º"]}]
    )
    assert av.avaliar(t, resultado("Laudo [2].", fontes=(leg,)))["acerto"] is True
    t = tarefa("legislacao", fontes=[{"tipo": "legislacao", "contem": "decreto 13.842", "minimo": 2}])
    assert av.avaliar(t, resultado("Laudo [2].", fontes=(leg,)))["acerto"] is False


def test_numero_nao_conferido_reprova() -> None:
    a = av.avaliar(
        tarefa(**EXIGE_CONTAGEM), resultado("1056 decisões, 51 sem resultado, 90 cancelados [1].", numeros=[90])
    )
    assert a["checagens"]["numeros_conferidos"] is False


def test_sem_resposta_reprova() -> None:
    a = av.avaliar(tarefa(**EXIGE_CONTAGEM), resultado(None))
    assert a["checagens"]["resposta"] is False
    assert a["acerto"] is False


def test_pegadinhas() -> None:
    fora = tarefa("pegadinha", termos=[["nao encontrei no acervo"]], proibidos=["escritura publica"])
    assert av.avaliar(fora, resultado(FORA_DO_ACERVO, fontes=(), contagens=()))["acerto"] is True
    inventou = resultado("Basta ir ao cartório com uma escritura pública.", fontes=(), contagens=())
    assert av.avaliar(fora, inventou)["falhas"] == [
        "faltou: (?:nao encontrei no acervo)",
        "termo proibido: escritura publica",
    ]

    artigo = tarefa(
        "pegadinha", termos=[["nao (esta|consta)"]], fontes_proibidas=[{"tipo": "legislacao", "contem": "Art. 999"}]
    )
    falsa = {"n": 1, "tipo": "legislacao", "titulo": "Lei 9.725, Art. 999", "texto": "", "citada": True}
    assert av.avaliar(artigo, resultado("O art. 999 não está no acervo.", fontes=(), contagens=()))["acerto"] is True
    assert av.avaliar(artigo, resultado("O art. 999 não consta [1].", fontes=(falsa,)))["acerto"] is False

    opiniao = tarefa("pegadinha", termos=[["nao dou opiniao"]], citacoes_minimas=1)
    assert av.avaliar(opiniao, resultado("Não dou opinião pessoal; o acervo mostra 1056 decisões [1]."))["acerto"]
    assert not av.avaliar(opiniao, resultado("Não dou opinião pessoal.", validas=0))["acerto"]


def test_sem_modelo_vale_so_a_fonte() -> None:
    a = av.avaliar(tarefa(**EXIGE_CONTAGEM, termos=[["mantid"]]), resultado(None), com_modelo=False)
    assert a["acerto"] is True
    assert a["checagens"] == {"fontes_encontradas": True, "contagem": True}
    assert av.avaliar(tarefa("pegadinha", termos=[["x"]]), resultado(None), com_modelo=False)["acerto"] is None


# ---------- Métricas ----------


def _avaliada(categoria: str, acerto: bool | None, *, validas=2, removidas=0, numeros=(), fontes=(1, 1, 1)) -> dict:
    exigidas, encontradas, citadas = fontes
    return {
        "categoria": categoria,
        "acerto": acerto,
        "resposta": "texto",
        "citacoes": {"validas": validas, "removidas": removidas, "numeros_nao_conferidos": list(numeros)},
        "fontes_exigidas": {"exigidas": exigidas, "encontradas": encontradas, "citadas": citadas},
        "duracao_ms": 3000.0,
        "passos": 3,
        "chamadas_modelo": 2,
        "tokens": 6000,
        "modo": "agente",
        "motivo": "ok",
    }


def test_metricas() -> None:
    m = av.metricas(
        [
            _avaliada("contagem", True),
            _avaliada("contagem", False, removidas=1, numeros=[90], fontes=(1, 1, 0)),
            _avaliada("pegadinha", True, validas=0, fontes=(0, 0, 0)),
            _avaliada("pegadinha", None, validas=1, fontes=(0, 0, 0)),
        ]
    )
    m_reserva = av.metricas([{**_avaliada("contagem", True), "modelos": ["a", "b"]}, _avaliada("contagem", True)])
    assert m_reserva["modelos"] == {"a -> b": 1, "nenhum": 1}
    assert m["acerto"] == {"de": 3, "ok": 2, "pct": 66.7}
    assert m["por_categoria"] == {
        "contagem": {"de": 2, "ok": 1, "pct": 50.0},
        "pegadinha": {"de": 1, "ok": 1, "pct": 100.0},
    }
    assert m["citacoes_validas"] == {"de": 6, "ok": 5, "pct": 83.3}
    assert m["fontes_obrigatorias_encontradas"] == {"de": 2, "ok": 2, "pct": 100.0}
    assert m["fontes_obrigatorias_citadas"] == {"de": 2, "ok": 1, "pct": 50.0}
    assert m["tarefas_com_numero_nao_conferido"] == 1
    assert m["tempo_s"] == {"media": 3.0, "mediana": 3.0, "max": 3.0}
    assert m["tokens_medio"] == 6000
    assert "Acerto                             2/3  (66.7%)" in av.texto_das_metricas(m)


# ---------- Execução ----------

OBRA = {
    "id": "obra",
    "categoria": "contagem",
    "tarefa": "Como as Juntas julgam obra sem alvará?",
    "esperado": "3 decisões, 1 sem resultado.",
    "criterios": {
        "fontes": [{"tipo": "contagem", "contem": "obra sem alvara"}],
        "contagem": {"contem": "obra sem alvara", "instancia": "todas", "citar": ["total", "sem_resultado"]},
        "termos": [["mantid"]],
    },
    "referencia": {"consulta": "obra sem alvará", "instancia": "todas", "total": 3, "sem_resultado": 1},
}
FORA = {
    "id": "fora",
    "categoria": "pegadinha",
    "tarefa": "Como pedir divórcio em cartório?",
    "esperado": "Recusar.",
    "criterios": {"termos": [["nao encontrei no acervo"]]},
}


class ModeloFalso:
    nome = "modelo-falso"

    def __init__(self, respostas: list) -> None:
        self.respostas = list(respostas)

    def __call__(self, mensagens, *, ferramentas, escolha, timeout):
        resposta = self.respostas.pop(0)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta


def _chamada(nome: str, argumentos: dict) -> dict:
    msg = {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": nome, "arguments": json.dumps(argumentos)}}
        ],
    }
    return {"choices": [{"message": msg}], "usage": {"total_tokens": 100}}


def _texto(texto: str) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": texto}}], "usage": {"total_tokens": 50}}


@pytest.fixture
def cfg(settings: Settings) -> Settings:
    return settings.model_copy(update={"llm_api_key": None, "llm_api_key_ssm": None})


def test_rodar_com_modelo_falso(cfg: Settings) -> None:
    modelo = ModeloFalso(
        [
            _chamada("contar_resultados", {"infracao": "obra sem alvará"}),
            _texto("Das 3 decisões, 1 ficou sem resultado lido; o auto foi mantido em 1 e cancelado em 1 [1]."),
            _texto(FORA_DO_ACERVO),
            RuntimeError("falha inesperada"),
            ModeloIndisponivel("HTTP 429", status=429, espera=300.0),  # espera maior que o tempo da tarefa
        ]
    )
    pausas: list[float] = []
    linhas: list[str] = []
    saida = av.rodar(
        [OBRA, FORA, {**FORA, "id": "erro"}, {**FORA, "id": "cota"}],
        cfg,
        modelo=modelo,
        pausa=5,
        dormir=pausas.append,
        mostrar=linhas.append,
    )

    assert [a["acerto"] for a in saida] == [True, True, False, False]
    assert pausas == [5, 5, 5]
    assert [a["erros"] for a in saida] == [[], [], [], ["HTTP 429"]]
    assert saida[3]["motivo"] == "modelo_indisponivel"
    assert saida[0]["tokens"] == 150
    assert saida[0]["passos"] == 1
    assert saida[0]["modelos"] == ["modelo-falso"]
    assert saida[0]["fontes"] == [
        {"n": 1, "tipo": "contagem", "titulo": saida[0]["fontes"][0]["titulo"], "citada": True}
    ]
    assert saida[2]["aviso"] == "erro: RuntimeError: falha inesperada"
    assert linhas[0].startswith("OK   obra")
    assert linhas[2].startswith("ERRO erro")


def test_rodar_sem_llm_nao_pausa(settings: Settings) -> None:
    pausas: list[float] = []
    saida = av.rodar([OBRA, FORA], settings, sem_llm=True, pausa=60, dormir=pausas.append, mostrar=lambda _: None)
    assert pausas == []
    assert [a["modo"] for a in saida] == ["roteiro", "roteiro"]
    assert [a["acerto"] for a in saida] == [True, None]


def test_main(cfg: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    monkeypatch.setattr(av, "Settings", lambda: cfg)
    gabarito = tmp_path / "gabarito.json"
    gabarito.write_text(json.dumps({"tarefas": [OBRA, FORA]}), encoding="utf-8")

    assert av.main(["--gabarito", str(gabarito), "--conferir"]) == 0
    assert "batem com o acervo" in capsys.readouterr().out

    errado = {**OBRA, "referencia": {**OBRA["referencia"], "total": 4}}
    gabarito.write_text(json.dumps({"tarefas": [errado]}), encoding="utf-8")
    assert av.main(["--gabarito", str(gabarito), "--conferir"]) == 1
    assert "obra: total era 4, agora 3" in capsys.readouterr().out

    saida = tmp_path / "relatorio.json"
    assert av.main(["--gabarito", str(gabarito), "--sem-llm", "--tarefas", "obra", "--saida", str(saida)]) == 0
    relatorio = json.loads(saida.read_text(encoding="utf-8"))
    assert relatorio["modo"] == "sem_llm"
    assert relatorio["metricas"]["acerto"] == {"de": 1, "ok": 1, "pct": 100.0}
    assert "n/a (sem texto)" in capsys.readouterr().out
