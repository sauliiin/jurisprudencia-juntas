"""Loop do agente com um modelo falso (respostas fixas): ferramentas, citações, números, limites e roteiro."""

from __future__ import annotations

import copy
import io
import json
import logging
import urllib.error

import pytest
from pydantic import SecretStr

from api.agente import ferramentas, loop
from api.agente.loop import FerramentasRecusadas, ModeloHttp, conferir_numeros, executar_tarefa
from api.config import Settings
from api.services import legislacao, llm, pergunta
from api.services.llm import ModeloIndisponivel

TAREFA = "Analise o auto de infração por obra sem alvará e diga como as Juntas costumam julgar, com a base legal."


@pytest.fixture(autouse=True)
def _limpa_caches():
    legislacao._carregar.cache_clear()
    pergunta._carregar.cache_clear()
    yield
    legislacao._carregar.cache_clear()
    pergunta._carregar.cache_clear()


@pytest.fixture
def cfg(settings: Settings) -> Settings:
    return settings.model_copy(update={"llm_api_key": None, "llm_api_key_ssm": None, "agente_max_passos": 6})


class Relogio:
    def __init__(self) -> None:
        self.agora = 0.0

    def __call__(self) -> float:
        return self.agora


class ModeloFalso:
    """Devolve as respostas na ordem; uma exceção na lista é levantada. Guarda cada pedido."""

    nome = "modelo-falso"

    def __init__(self, respostas: list, relogio: Relogio | None = None, custo: float = 0.0) -> None:
        self.respostas = list(respostas)
        self.pedidos: list[dict] = []
        self.relogio, self.custo = relogio, custo

    def __call__(self, mensagens, *, ferramentas, escolha, timeout):
        self.pedidos.append(
            {"mensagens": copy.deepcopy(mensagens), "ferramentas": ferramentas, "escolha": escolha, "timeout": timeout}
        )
        if self.relogio:
            self.relogio.agora += self.custo
        resposta = self.respostas.pop(0)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta


_ids = iter(range(1, 1000))


def chamada(nome: str, argumentos: dict | str) -> dict:
    texto = argumentos if isinstance(argumentos, str) else json.dumps(argumentos, ensure_ascii=False)
    return {"id": f"call_{next(_ids)}", "type": "function", "function": {"name": nome, "arguments": texto}}


def pede(*chamadas: dict, texto: str = "") -> dict:
    msg = {"role": "assistant", "content": texto, "tool_calls": list(chamadas)}
    return {"choices": [{"message": msg}], "usage": {"total_tokens": 100}}


def responde(texto: str) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": texto}}], "usage": {"total_tokens": 50}}


CONTAR = ("contar_resultados", {"infracao": "obra sem alvará"})
ENTENDIMENTO = ("buscar_entendimento", {"consulta": "obra sem alvará de construção"})
RESPOSTA_BOA = (
    "Das 3 decisões sobre obra sem alvará, 1 ficou sem resultado lido; o auto foi mantido em 1 e cancelado em 1 [1]. "
    "O Entendimento considera a fundação parte da obra [2]."
)


# ---------- O caminho feliz ----------


def test_agente_consulta_ferramentas_e_cita(cfg: Settings) -> None:
    modelo = ModeloFalso([pede(chamada(*CONTAR), chamada(*ENTENDIMENTO)), responde(RESPOSTA_BOA)])
    r = executar_tarefa(TAREFA, cfg, modelo=modelo)

    assert r["resposta"] == RESPOSTA_BOA
    assert r["aviso"] is None
    assert (r["modo"], r["motivo"], r["modelo"]) == ("agente", "ok", "modelo-falso")
    assert (r["passos"], r["chamadas_modelo"]) == (2, 2)
    assert r["citacoes"] == {"validas": 2, "removidas": 0, "citadas": [1, 2], "numeros_nao_conferidos": []}
    assert [(f["n"], f["tipo"], f["citada"]) for f in r["fontes"]] == [(1, "contagem", True), (2, "entendimento", True)]
    # A contagem estruturada vem dos dados, com todas as categorias.
    [contagem] = r["contagens"]
    assert (contagem["n"], contagem["total"], contagem["sem_resultado"]) == (1, 3, 1)
    assert r["rastro"] is None


def test_o_que_vai_para_o_modelo(cfg: Settings) -> None:
    modelo = ModeloFalso([pede(chamada(*CONTAR), texto="Vou contar."), responde(RESPOSTA_BOA)])
    executar_tarefa(TAREFA, cfg, modelo=modelo)
    primeiro, segundo = modelo.pedidos
    assert primeiro["escolha"] == "auto"
    assert [f["function"]["name"] for f in primeiro["ferramentas"]] == list(ferramentas.NOMES)
    sistema, usuario = primeiro["mensagens"]
    assert sistema["role"] == "system"
    assert "Nunca cite número que não veio de uma ferramenta" in sistema["content"]
    assert usuario == {"role": "user", "content": TAREFA}
    # Segunda rodada: o pedido do modelo e o resultado da ferramenta, ligado pelo id da chamada.
    assistente, ferramenta = segundo["mensagens"][2:]
    assert assistente["tool_calls"][0]["function"]["name"] == "contar_resultados"
    assert ferramenta["role"] == "tool"
    assert ferramenta["tool_call_id"] == assistente["tool_calls"][0]["id"]
    assert json.loads(ferramenta["content"])["total"] == 3


def test_rastro(cfg: Settings) -> None:
    modelo = ModeloFalso(
        [pede(chamada(*CONTAR), texto="<think>hmm</think>Primeiro a contagem."), responde(RESPOSTA_BOA)]
    )
    r = executar_tarefa(TAREFA, cfg, modelo=modelo, rastro=True)
    m1, f1, m2 = r["rastro"]
    assert (m1["tipo"], m1["pedidas"], m1["nota"], m1["tokens"]) == (
        "modelo",
        ["contar_resultados"],
        "Primeiro a contagem.",
        100,
    )
    assert (f1["tipo"], f1["ferramenta"], f1["argumentos"], f1["resultados"]) == (
        "ferramenta",
        "contar_resultados",
        {"infracao": "obra sem alvará"},
        1,
    )
    assert (m2["tipo"], m2["pedidas"]) == ("modelo", None)
    assert [p["n"] for p in r["rastro"]] == [1, 2, 3]


def test_pensamento_sai_da_resposta(cfg: Settings) -> None:
    modelo = ModeloFalso(
        [pede(chamada(*CONTAR)), responde("<think>calcular</think>São 3 decisões, 1 sem resultado [1].")]
    )
    assert executar_tarefa(TAREFA, cfg, modelo=modelo)["resposta"] == "São 3 decisões, 1 sem resultado [1]."


# ---------- Guardrails ----------


def test_citacao_inventada_sai(cfg: Settings) -> None:
    modelo = ModeloFalso(
        [pede(chamada(*CONTAR)), responde("São 3 decisões, 1 sem resultado [1]. Há um precedente [7].")]
    )
    r = executar_tarefa(TAREFA, cfg, modelo=modelo)
    assert r["resposta"] == "São 3 decisões, 1 sem resultado [1]. Há um precedente."
    assert r["citacoes"]["removidas"] == 1
    assert r["aviso"] == loop.AVISO_CITACAO_REMOVIDA


def test_numero_que_nao_bate_com_a_contagem(cfg: Settings) -> None:
    modelo = ModeloFalso([pede(chamada(*CONTAR)), responde("São 3 decisões, 1 sem resultado, e 40 cancelados [1].")])
    r = executar_tarefa(TAREFA, cfg, modelo=modelo)
    assert r["citacoes"]["numeros_nao_conferidos"] == [40]
    assert r["aviso"] == loop.AVISO_NUMEROS.format("40")


def test_resposta_sem_citacao_avisa(cfg: Settings) -> None:
    modelo = ModeloFalso([pede(chamada(*ENTENDIMENTO)), responde("A fundação já é obra.")])
    r = executar_tarefa(TAREFA, cfg, modelo=modelo)
    assert r["resposta"] == "A fundação já é obra."
    assert r["aviso"] == loop.AVISO_SEM_CITACAO


def test_resposta_sem_consultar_o_acervo_e_descartada(cfg: Settings) -> None:
    r = executar_tarefa(TAREFA, cfg, modelo=ModeloFalso([responde("As Juntas sempre cancelam esses autos.")]))
    assert r["resposta"] is None
    assert r["aviso"] == loop.AVISO_SEM_FONTE
    assert r["fontes"] == []


@pytest.mark.parametrize("texto", [loop.FORA_DO_ACERVO, f"{loop.SEM_OPINIAO} O acervo não traz juízo de valor."])
def test_recusa_sem_fonte_e_mantida(cfg: Settings, texto: str) -> None:
    r = executar_tarefa("Qual a sua opinião sobre a multa?", cfg, modelo=ModeloFalso([responde(texto)]))
    assert r["resposta"] == texto
    assert r["aviso"] is None


def test_argumentos_que_nao_sao_json(cfg: Settings) -> None:
    modelo = ModeloFalso([pede(chamada("contar_resultados", "{infracao: obra")), responde(loop.FORA_DO_ACERVO)])
    r = executar_tarefa(TAREFA, cfg, modelo=modelo, rastro=True)
    assert r["rastro"][1]["erro"] == "Os argumentos não vieram como um objeto JSON."
    assert json.loads(modelo.pedidos[1]["mensagens"][-1]["content"]) == {
        "erro": "Os argumentos não vieram como um objeto JSON."
    }


def test_ferramenta_com_erro_volta_para_o_modelo(cfg: Settings) -> None:
    modelo = ModeloFalso([pede(chamada("buscar_legislacao", {"artigo": "5"})), responde(loop.FORA_DO_ACERVO)])
    executar_tarefa(TAREFA, cfg, modelo=modelo)
    assert "Informe a norma" in json.loads(modelo.pedidos[1]["mensagens"][-1]["content"])["erro"]


def test_resultado_grande_e_cortado(cfg: Settings) -> None:
    pequeno = cfg.model_copy(update={"agente_max_chars": 500})
    modelo = ModeloFalso([pede(chamada("buscar_decisoes", {"consulta": "obra"})), responde(loop.FORA_DO_ACERVO)])
    executar_tarefa(TAREFA, pequeno, modelo=modelo)
    conteudo = modelo.pedidos[1]["mensagens"][-1]["content"]
    assert len(conteudo) == 500 + len(" …(cortado)")


# ---------- Limites ----------


def test_limite_de_passos_obriga_a_responder(cfg: Settings) -> None:
    dois = cfg.model_copy(update={"agente_max_passos": 2})
    modelo = ModeloFalso([pede(chamada(*CONTAR)), pede(chamada(*ENTENDIMENTO)), responde(RESPOSTA_BOA)])
    r = executar_tarefa(TAREFA, dois, modelo=modelo)
    assert [p["escolha"] for p in modelo.pedidos] == ["auto", "auto", "none"]
    assert modelo.pedidos[2]["mensagens"][-1]["content"].startswith("Limite atingido")
    assert (r["passos"], r["motivo"]) == (2, "limite_passos")
    assert r["resposta"] == RESPOSTA_BOA
    assert r["aviso"] == loop.AVISO_LIMITE_PASSOS


def test_chamadas_alem_do_limite_nao_executam(cfg: Settings) -> None:
    um = cfg.model_copy(update={"agente_max_passos": 1})
    modelo = ModeloFalso([pede(chamada(*CONTAR), chamada(*ENTENDIMENTO)), responde(RESPOSTA_BOA)])
    r = executar_tarefa(TAREFA, um, modelo=modelo)
    assert r["passos"] == 1
    ultima = modelo.pedidos[1]["mensagens"][-1]
    assert ultima["role"] == "user"  # o pedido para responder já
    recusada = modelo.pedidos[1]["mensagens"][-2]
    assert json.loads(recusada["content"])["erro"].startswith("Limite de consultas")


def test_modelo_que_insiste_em_ferramentas_no_limite(cfg: Settings) -> None:
    um = cfg.model_copy(update={"agente_max_passos": 1})
    modelo = ModeloFalso([pede(chamada(*CONTAR)), pede(chamada(*ENTENDIMENTO))])
    r = executar_tarefa(TAREFA, um, modelo=modelo)
    assert r["resposta"] is None
    assert r["aviso"] == f"{loop.AVISO_LIMITE_PASSOS} {loop.AVISO_SEM_MODELO}"
    assert len(r["fontes"]) == 1


def test_perto_do_tempo_limite_obriga_a_responder(cfg: Settings) -> None:
    relogio = Relogio()
    modelo = ModeloFalso([pede(chamada(*CONTAR)), pede(chamada(*ENTENDIMENTO)), responde(RESPOSTA_BOA)], relogio, 9)
    r = executar_tarefa(TAREFA, cfg, modelo=modelo, relogio=relogio)
    # 24 s: 0 -> 9 (pede), 9 -> 18 (pede), faltam 6 s (< reserva de 7): a terceira tem de responder.
    assert [p["escolha"] for p in modelo.pedidos] == ["auto", "auto", "none"]
    assert r["motivo"] == "limite_tempo"
    assert r["aviso"] == loop.AVISO_LIMITE_TEMPO
    assert r["resposta"] == RESPOSTA_BOA
    # A espera de cada chamada cabe no tempo que sobra.
    assert modelo.pedidos[2]["timeout"] == pytest.approx(5.5)


def test_tempo_esgotado_devolve_o_que_encontrou(cfg: Settings) -> None:
    relogio = Relogio()
    modelo = ModeloFalso([pede(chamada(*CONTAR))], relogio, custo=23)
    r = executar_tarefa(TAREFA, cfg, modelo=modelo, relogio=relogio)
    assert r["resposta"] is None
    assert r["motivo"] == "limite_tempo"
    assert r["aviso"] == f"{loop.AVISO_LIMITE_TEMPO} {loop.AVISO_SEM_MODELO}"
    assert r["fontes"][0]["tipo"] == "contagem"


def test_rodadas_tem_teto(cfg: Settings) -> None:
    # Ferramentas desconhecidas também contam passo: o loop não roda para sempre.
    modelo = ModeloFalso([pede(chamada("nada", {})) for _ in range(6)] + [responde(loop.FORA_DO_ACERVO)])
    r = executar_tarefa(TAREFA, cfg, modelo=modelo)
    assert r["passos"] == 6
    assert r["motivo"] == "limite_passos"


# ---------- Falhas do modelo e roteiro fixo ----------


def test_sem_chave_usa_o_roteiro_fixo(cfg: Settings) -> None:
    r = executar_tarefa(TAREFA, cfg, rastro=True)
    assert (r["modo"], r["motivo"], r["modelo"], r["resposta"]) == ("roteiro", "sem_chave", None, None)
    assert r["aviso"] == loop.AVISO_SEM_MODELO
    assert [p["ferramenta"] for p in r["rastro"]] == [
        "buscar_entendimento",
        "contar_resultados",
        "buscar_decisoes",
        "buscar_legislacao",
    ]
    assert r["rastro"][2]["argumentos"] == {"consulta": "obra sem alvara", "limite": 3}
    # A legislação é buscada pela citação do auto da primeira decisão.
    assert r["rastro"][3]["argumentos"] == {"consulta": "LEI 9725/09 - ART. 12"}
    assert r["contagens"][0]["total"] == 3
    assert {f["tipo"] for f in r["fontes"]} == {"entendimento", "contagem", "decisao"}


def test_roteiro_sem_infracao_conhecida(cfg: Settings) -> None:
    r = executar_tarefa("O que é a dupla visita?", cfg, rastro=True)
    assert [p["ferramenta"] for p in r["rastro"]] == ["buscar_entendimento", "buscar_legislacao"]


def test_provedor_sem_tool_calling_usa_roteiro_e_escreve(cfg: Settings) -> None:
    modelo = ModeloFalso(
        [FerramentasRecusadas("HTTP 400", status=400), responde("São 3 decisões, 1 sem resultado [2].")]
    )
    r = executar_tarefa(TAREFA, cfg, modelo=modelo)
    assert (r["modo"], r["motivo"]) == ("roteiro", "ferramentas_recusadas")
    assert r["resposta"] == "São 3 decisões, 1 sem resultado [2]."
    escrita = modelo.pedidos[1]
    assert escrita["ferramentas"] is None
    assert "As fontes numeradas abaixo" in escrita["mensagens"][0]["content"]
    assert escrita["mensagens"][1]["content"].startswith("Fontes do acervo:\n\n[1] ")


def test_tool_use_failed_tenta_de_novo(cfg: Settings) -> None:
    falhou = FerramentasRecusadas("HTTP 400", status=400, codigo="tool_use_failed")
    modelo = ModeloFalso([falhou, pede(chamada(*CONTAR)), responde("São 3 decisões, 1 sem resultado [1].")])
    r = executar_tarefa(TAREFA, cfg, modelo=modelo)
    assert (r["modo"], r["motivo"], r["chamadas_modelo"]) == ("agente", "ok", 3)


def test_recusa_no_meio_escreve_com_o_que_ja_tem(cfg: Settings) -> None:
    modelo = ModeloFalso(
        [pede(chamada(*CONTAR)), FerramentasRecusadas("HTTP 400", status=400), responde("São 3 decisões [1].")]
    )
    r = executar_tarefa(TAREFA, cfg, modelo=modelo)
    assert (r["modo"], r["passos"], r["resposta"]) == ("agente", 1, "São 3 decisões [1].")


def test_limite_de_uso_espera_e_tenta_de_novo(cfg: Settings) -> None:
    esperas: list[float] = []
    limite = ModeloIndisponivel("HTTP 429", status=429, espera=2.0)
    modelo = ModeloFalso([pede(chamada(*CONTAR)), limite, responde("São 3 decisões, 1 sem resultado [1].")])
    r = executar_tarefa(TAREFA, cfg, modelo=modelo, dormir=esperas.append)
    assert esperas == [2.0]
    assert r["motivo"] == "ok"


def test_limite_de_uso_de_novo_depois_da_espera(cfg: Settings) -> None:
    esperas: list[float] = []
    curto = ModeloIndisponivel("HTTP 429", status=429, espera=2.0)
    modelo = ModeloFalso([pede(chamada(*CONTAR)), curto, ModeloIndisponivel("HTTP 429", status=429, espera=12.0)])
    r = executar_tarefa(TAREFA, cfg, modelo=modelo, dormir=esperas.append)
    assert esperas == [2.0]
    assert (r["motivo"], r["resposta"]) == ("modelo_indisponivel", None)
    # O aviso usa a espera da última falha.
    assert r["aviso"] == loop.AVISO_LIMITE_USO.format(quando="em cerca de 15 segundos")


def test_limite_de_uso_longo_demais_desiste(cfg: Settings) -> None:
    longo = ModeloIndisponivel("HTTP 429", status=429, espera=60.0)
    r = executar_tarefa(TAREFA, cfg, modelo=ModeloFalso([pede(chamada(*CONTAR)), longo]), dormir=pytest.fail)
    assert (r["motivo"], r["resposta"]) == ("modelo_indisponivel", None)
    # Limite de uso: o aviso diz o que houve e quando tentar de novo.
    assert r["aviso"] == loop.AVISO_LIMITE_USO.format(quando="em cerca de um minuto")
    assert len(r["fontes"]) == 1


@pytest.mark.parametrize(
    ("falha", "aviso"),
    [
        (ModeloIndisponivel("URLError"), loop.AVISO_SEM_MODELO),
        (
            ModeloIndisponivel("HTTP 429", status=429, espera=60.0),
            loop.AVISO_LIMITE_USO.format(quando="em cerca de um minuto"),
        ),
    ],
    ids=["fora_do_ar", "cota_esgotada"],
)
def test_modelo_indisponivel_no_inicio_usa_o_roteiro(cfg: Settings, falha: ModeloIndisponivel, aviso: str) -> None:
    modelo = ModeloFalso([falha])
    r = executar_tarefa(TAREFA, cfg, modelo=modelo, rastro=True, dormir=pytest.fail)
    assert (r["modo"], r["motivo"], r["resposta"]) == ("roteiro", "modelo_indisponivel", None)
    assert r["aviso"] == aviso
    # Uma chamada só: o roteiro não pede ao modelo, fora do ar, que escreva a resposta.
    assert r["chamadas_modelo"] == len(modelo.pedidos) == 1
    assert r["rastro"][0]["erro"] == str(falha)
    assert [p["ferramenta"] for p in r["rastro"][1:]] == [
        "buscar_entendimento",
        "contar_resultados",
        "buscar_decisoes",
        "buscar_legislacao",
    ]
    assert r["contagens"][0]["total"] == 3
    assert {f["tipo"] for f in r["fontes"]} == {"entendimento", "contagem", "decisao"}


# ---------- Modelo reserva ----------


def _reserva(respostas: list) -> ModeloFalso:
    modelo = ModeloFalso(respostas)
    modelo.nome = "modelo-reserva"
    return modelo


def test_reserva_assume_quando_o_modelo_atinge_o_limite(cfg: Settings) -> None:
    limite = ModeloIndisponivel("HTTP 429", status=429, espera=60.0)
    primeiro = ModeloFalso([pede(chamada(*CONTAR)), limite])
    reserva = _reserva([responde("São 3 decisões, 1 sem resultado [1].")])
    r = executar_tarefa(TAREFA, cfg, modelo=primeiro, reservas=[reserva], rastro=True, dormir=pytest.fail)
    assert (r["motivo"], r["resposta"], r["aviso"]) == ("ok", "São 3 decisões, 1 sem resultado [1].", None)
    assert (r["modelo"], r["modelos"]) == ("modelo-reserva", ["modelo-falso", "modelo-reserva"])
    # O reserva continua a mesma conversa: recebe o pedido de ferramenta e o resultado.
    assert [m["role"] for m in reserva.pedidos[0]["mensagens"]] == ["system", "user", "assistant", "tool"]
    modelos = [(p["modelo"], p["erro"]) for p in r["rastro"] if p["tipo"] == "modelo"]
    assert modelos == [("modelo-falso", None), ("modelo-falso", "HTTP 429"), ("modelo-reserva", None)]


def test_reserva_fica_ate_o_fim_da_tarefa(cfg: Settings) -> None:
    primeiro = ModeloFalso([ModeloIndisponivel("HTTP 503", status=503)])
    reserva = _reserva([pede(chamada(*CONTAR)), responde("São 3 decisões [1].")])
    r = executar_tarefa(TAREFA, cfg, modelo=primeiro, reservas=[reserva])
    assert (r["modo"], r["motivo"], r["modelos"]) == ("agente", "ok", ["modelo-reserva"])
    assert (len(primeiro.pedidos), len(reserva.pedidos)) == (1, 2)


@pytest.mark.parametrize(
    "falha",
    [ModeloIndisponivel("URLError"), ModeloIndisponivel("HTTP 401", status=401)],
    ids=["sem_resposta_do_servidor", "chave_recusada"],
)
def test_reserva_so_para_limite_de_uso_ou_erro_no_servidor(cfg: Settings, falha: ModeloIndisponivel) -> None:
    # Demora ou rede caída já gastaram o tempo da tarefa; 401 é a chave, que o reserva compartilha.
    reserva = _reserva([responde("nada")])
    r = executar_tarefa(TAREFA, cfg, modelo=ModeloFalso([falha]), reservas=[reserva])
    assert (r["modo"], r["motivo"]) == ("roteiro", "modelo_indisponivel")
    assert reserva.pedidos == []


def test_reserva_tambem_no_limite(cfg: Settings) -> None:
    limite = ModeloIndisponivel("HTTP 429", status=429, espera=12.0)
    reserva = _reserva([ModeloIndisponivel("HTTP 429", status=429, espera=60.0)])
    r = executar_tarefa(
        TAREFA, cfg, modelo=ModeloFalso([pede(chamada(*CONTAR)), limite]), reservas=[reserva], dormir=pytest.fail
    )
    assert (r["motivo"], r["resposta"], r["modelos"]) == ("modelo_indisponivel", None, ["modelo-falso"])
    assert r["aviso"] == loop.AVISO_LIMITE_USO.format(quando="em cerca de um minuto")
    assert len(r["fontes"]) == 1


def test_modelo_http_com_reserva_configurada(cfg: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    modelos: list[str] = []

    def urlopen(req, timeout):
        corpo = json.loads(req.data)
        modelos.append(corpo["model"])
        if corpo["model"] == cfg.llm_modelo:
            raise _erro_http(429, b"{}", {"retry-after": "30"})
        return _Resposta(json.dumps(responde(loop.FORA_DO_ACERVO)).encode())

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    com_chave = cfg.model_copy(update={"llm_api_key": SecretStr("chave"), "agente_modelo_reserva": "reserva/x"})
    r = executar_tarefa("Como pedir divórcio em cartório?", com_chave)
    assert (modelos, r["modelo"], r["resposta"]) == ([cfg.llm_modelo, "reserva/x"], "reserva/x", loop.FORA_DO_ACERVO)

    modelos.clear()
    sem_reserva = com_chave.model_copy(update={"agente_modelo_reserva": ""})
    r = executar_tarefa("Como pedir divórcio em cartório?", sem_reserva)
    assert (modelos, r["motivo"]) == ([cfg.llm_modelo], "modelo_indisponivel")


# ---------- Formatos de citação e avisos ----------


def test_citacoes_em_colchetes_largos_viram_o_padrao(cfg: Settings) -> None:
    assert loop.citacoes_padrao("a【1】 b【2, 3】 c【4†L1-L3】 d[5]") == "a[1] b[2, 3] c[4] d[5]"
    modelo = ModeloFalso([pede(chamada(*CONTAR)), responde("São 3 decisões, 1 sem resultado【1】.")])
    r = executar_tarefa(TAREFA, cfg, modelo=modelo)
    assert (r["resposta"], r["aviso"], r["citacoes"]["validas"]) == ("São 3 decisões, 1 sem resultado[1].", None, 1)


@pytest.mark.parametrize(
    ("espera", "quando"),
    [
        (None, "em cerca de um minuto"),
        (2.0, "em cerca de 5 segundos"),
        (12.0, "em cerca de 15 segundos"),
        (60.0, "em cerca de um minuto"),
        (3600.0, "mais tarde"),
    ],
)
def test_quando_tentar_de_novo(espera: float | None, quando: str) -> None:
    assert loop.quando_tentar(espera) == quando


def test_log_do_agente_sem_o_texto_da_tarefa(cfg: Settings, caplog) -> None:
    modelo = ModeloFalso([pede(chamada(*CONTAR)), responde("São 3 decisões, 1 sem resultado [1].")])
    with caplog.at_level(logging.INFO, logger="api"):
        executar_tarefa(TAREFA, cfg, modelo=modelo)
    mensagens = [r.msg for r in caplog.records]
    assert mensagens == ["agente_modelo", "agente_ferramenta", "agente_modelo", "agente"]
    final = caplog.records[-1]
    assert (final.caracteres, final.passos, final.citacoes_validas, final.tokens) == (len(TAREFA), 1, 1, 150)
    tudo = json.dumps([vars(r) for r in caplog.records], default=str, ensure_ascii=False)
    assert "obra sem alvará" not in tudo
    assert TAREFA not in tudo


# ---------- Conferência dos números ----------


def test_conferir_numeros() -> None:
    contagens = [{"n": 4, "total": 538, "sem_resultado": 33, "por_instancia": {"1a_instancia": {"total": 420}}}]
    texto = (
        "São 538 decisões, 420 de 1ª instância, 33 sem resultado [4]. Foram 999 cancelados [4]. "
        "A Lei 9.725/09 vale para 3 pavimentos [8]. Em 1.234 casos [4]."
    )
    assert conferir_numeros(texto, contagens) == [999, 1234]
    assert conferir_numeros("Nada citado: 77 casos.", contagens) == []


def test_milhar_com_espaco_fino_vira_ponto() -> None:
    # Os gpt-oss escrevem "1 056" com espaço fino (U+202F); sem o ajuste, a conferência lia 1 e 56.
    texto = "São 1\u202f056 decisões\u202f[4], cerca de\u202f5\u202f%; e 2\u00a0345\u202f678 no total."
    contagens = [{"n": 4, "total": 1056}]
    assert conferir_numeros("São 1\u202f056 decisões [4].", contagens) == [1, 56]
    assert loop.numeros_padrao(texto) == "São 1.056 decisões [4], cerca de 5 %; e 2.345.678 no total."
    assert conferir_numeros(loop.numeros_padrao("São 1\u202f056 decisões\u202f[4]."), contagens) == []
    assert (
        loop.numeros_padrao("Lei\u202f8.616/03, art.\u202f75, capítulo\u202fVI") == "Lei 8.616/03, art. 75, capítulo VI"
    )


# ---------- O modelo de verdade, por HTTP ----------


class _Resposta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def _http(monkeypatch: pytest.MonkeyPatch, resposta=None, erro=None) -> list[dict]:
    pedidos: list[dict] = []

    def urlopen(req, timeout):
        pedidos.append({"corpo": json.loads(req.data), "timeout": timeout})
        if erro:
            raise erro
        return _Resposta(json.dumps(resposta).encode())

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    return pedidos


def _erro_http(codigo: int, corpo: bytes = b"", headers: dict | None = None) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://x", codigo, "erro", headers or {}, io.BytesIO(corpo))


def test_modelo_http_manda_as_ferramentas(cfg: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    pedidos = _http(monkeypatch, responde("ok"))
    modelo = ModeloHttp(cfg.model_copy(update={"agente_modelo": "openai/gpt-oss-120b"}), "chave")
    assert modelo.nome == "openai/gpt-oss-120b"
    modelo([{"role": "user", "content": "oi"}], ferramentas=[{"type": "function"}], escolha="auto", timeout=5)
    corpo = pedidos[0]["corpo"]
    assert (corpo["model"], corpo["tool_choice"], corpo["tools"]) == (
        "openai/gpt-oss-120b",
        "auto",
        [{"type": "function"}],
    )
    modelo([], ferramentas=None, escolha="auto", timeout=5)
    assert "tools" not in pedidos[1]["corpo"]
    assert ModeloHttp(cfg, "chave").nome == cfg.llm_modelo


def test_modelo_http_recusa_de_ferramentas(cfg: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    corpo = json.dumps({"error": {"code": "tool_use_failed", "message": "Failed to call a function"}}).encode()
    _http(monkeypatch, erro=_erro_http(400, corpo))
    with pytest.raises(FerramentasRecusadas) as exc:
        ModeloHttp(cfg, "chave")([], ferramentas=[{"type": "function"}], escolha="auto", timeout=5)
    assert (exc.value.status, exc.value.codigo) == (400, "tool_use_failed")


def test_modelo_http_400_sem_ferramentas_nao_e_recusa(cfg: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    _http(monkeypatch, erro=_erro_http(400, b"nao json"))
    with pytest.raises(ModeloIndisponivel) as exc:
        ModeloHttp(cfg, "chave")([], ferramentas=None, escolha="auto", timeout=5)
    assert not isinstance(exc.value, FerramentasRecusadas)
    assert exc.value.codigo is None


def test_modelo_http_limite_de_uso(cfg: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    _http(monkeypatch, erro=_erro_http(429, b"{}", {"retry-after": "3"}))
    with pytest.raises(ModeloIndisponivel) as exc:
        ModeloHttp(cfg, "chave")([], ferramentas=None, escolha="auto", timeout=5)
    assert (exc.value.status, exc.value.espera) == (429, 3.0)


def test_chave_configurada_usa_o_modelo_http(cfg: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    pedidos = _http(monkeypatch, responde(loop.FORA_DO_ACERVO))
    com_chave = cfg.model_copy(update={"llm_api_key": SecretStr("chave")})
    r = executar_tarefa("Qual a previsão do tempo?", com_chave)
    assert (r["modo"], r["resposta"], r["modelo"]) == ("agente", loop.FORA_DO_ACERVO, cfg.llm_modelo)
    assert pedidos[0]["corpo"]["tools"]


# ---------- Resposta que parou no max_tokens ----------


def test_resposta_cortada_perde_o_paragrafo_incompleto(cfg: Settings) -> None:
    cortada = responde("São 3 decisões, 1 sem resultado [1].\n\nSobre a base legal: o art. 18 da Lei 9.")
    cortada["choices"][0]["finish_reason"] = "length"
    r = executar_tarefa(TAREFA, cfg, modelo=ModeloFalso([pede(chamada(*CONTAR)), cortada]))
    assert r["resposta"] == "São 3 decisões, 1 sem resultado [1]."
    assert r["aviso"] == loop.AVISO_CORTADA


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Um [1]. Dois.\n\nTrês incomp", "Um [1]. Dois."),
        ("Frase inteira [1]. Outra incomp", "Frase inteira [1]."),
        ("Sem ponto nenhum", "Sem ponto nenhum"),
    ],
)
def test_sem_trecho_cortado(texto: str, esperado: str) -> None:
    assert loop.sem_trecho_cortado(texto) == esperado
