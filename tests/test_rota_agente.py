"""POST /api/agente: schema da resposta, validação, erros padronizados, CORS e o modelo por HTTP."""

from __future__ import annotations

import io
import json

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from api.config import Settings
from api.main import create_app
from api.services import legislacao, llm, pergunta

TAREFA = "Como as Juntas julgam autos de infração por obra sem alvará?"


@pytest.fixture(autouse=True)
def _limpa_caches():
    legislacao._carregar.cache_clear()
    pergunta._carregar.cache_clear()
    yield
    legislacao._carregar.cache_clear()
    pergunta._carregar.cache_clear()


@pytest.fixture
def sem_chave(settings: Settings) -> Settings:
    return settings.model_copy(update={"llm_api_key": None, "llm_api_key_ssm": None})


def _post(cfg: Settings, corpo: dict, **kwargs):
    with TestClient(create_app(cfg)) as cliente:
        return cliente.post("/api/agente", json=corpo, **kwargs)


class _Resposta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


@pytest.fixture
def modelo_http(monkeypatch: pytest.MonkeyPatch):
    """O endpoint do modelo responde, em ordem: pede a contagem, depois escreve a resposta."""
    pedidos: list[dict] = []
    chamada = {"id": "c1", "type": "function", "function": {"name": "contar_resultados", "arguments": "{}"}}
    chamada["function"]["arguments"] = json.dumps({"infracao": "obra sem alvará"})
    respostas = [
        {"choices": [{"message": {"content": "", "tool_calls": [chamada]}}], "usage": {"total_tokens": 900}},
        {
            "choices": [{"message": {"content": "São 3 decisões, 1 sem resultado lido [1]. Também [5]."}}],
            "usage": {"total_tokens": 1200},
        },
    ]

    def urlopen(req, timeout):
        pedidos.append(json.loads(req.data))
        return _Resposta(json.dumps(respostas[len(pedidos) - 1]).encode())

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    return pedidos


def test_agente_sem_chave_devolve_o_que_as_ferramentas_acharam(sem_chave: Settings) -> None:
    resposta = _post(sem_chave, {"tarefa": TAREFA})
    assert resposta.status_code == 200
    assert resposta.headers["cache-control"] == "no-store"
    dados = resposta.json()
    assert (dados["modo"], dados["motivo"], dados["resposta"]) == ("roteiro", "sem_chave", None)
    assert dados["aviso"]
    assert dados["rastro"] is None
    [contagem] = dados["contagens"]
    assert (contagem["total"], contagem["sem_resultado"]) == (3, 1)
    assert set(contagem["por_instancia"]) == {"1a_instancia", "2a_instancia"}
    assert len(contagem["por_resultado"]) == 7
    assert {f["tipo"] for f in dados["fontes"]} >= {"contagem", "decisao"}
    assert all(f["citada"] is False for f in dados["fontes"])


def test_agente_com_rastro(sem_chave: Settings) -> None:
    dados = _post(sem_chave, {"tarefa": TAREFA, "rastro": True}).json()
    assert [p["tipo"] for p in dados["rastro"]] == ["ferramenta"] * dados["passos"]
    assert dados["rastro"][0]["ferramenta"] == "buscar_entendimento"


def test_agente_com_o_modelo_por_http(sem_chave: Settings, modelo_http) -> None:
    cfg = sem_chave.model_copy(update={"llm_api_key": SecretStr("chave-teste"), "agente_modelo": "modelo-agente"})
    dados = _post(cfg, {"tarefa": TAREFA, "rastro": True}).json()
    assert (dados["modo"], dados["motivo"], dados["modelo"]) == ("agente", "ok", "modelo-agente")
    # A citação [5] não veio de nenhuma ferramenta: sai.
    assert dados["resposta"] == "São 3 decisões, 1 sem resultado lido [1]. Também."
    assert dados["citacoes"] == {"validas": 1, "removidas": 1, "citadas": [1], "numeros_nao_conferidos": []}
    assert [p["tipo"] for p in dados["rastro"]] == ["modelo", "ferramenta", "modelo"]
    assert dados["rastro"][0]["tokens"] == 900
    primeiro, segundo = modelo_http
    assert primeiro["model"] == "modelo-agente"
    assert primeiro["tool_choice"] == "auto"
    assert len(primeiro["tools"]) == 4
    assert segundo["messages"][-1]["role"] == "tool"


@pytest.mark.parametrize(
    "corpo",
    [{}, {"tarefa": "curta"}, {"tarefa": "   espaços   "}, {"tarefa": "x" * 1001}, {"tarefa": TAREFA, "rastro": "sim"}],
)
def test_pedido_invalido(sem_chave: Settings, corpo: dict) -> None:
    resposta = _post(sem_chave, corpo)
    assert resposta.status_code == 422
    erro = resposta.json()["erro"]
    assert erro["codigo"] == "parametros_invalidos"
    assert erro["request_id"] == resposta.headers["x-request-id"]


def test_agente_so_aceita_post(sem_chave: Settings) -> None:
    with TestClient(create_app(sem_chave)) as cliente:
        resposta = cliente.get("/api/agente")
    assert resposta.status_code == 405
    assert resposta.json()["erro"]["codigo"] == "metodo_nao_permitido"


def test_cors_libera_o_post(sem_chave: Settings) -> None:
    with TestClient(create_app(sem_chave)) as cliente:
        resposta = cliente.options(
            "/api/agente",
            headers={"Origin": "https://juris.omniai.com.br", "Access-Control-Request-Method": "POST"},
        )
    assert resposta.status_code == 200
    assert "POST" in resposta.headers["access-control-allow-methods"]


def test_documentacao_da_rota(sem_chave: Settings) -> None:
    with TestClient(create_app(sem_chave)) as cliente:
        esquema = cliente.get("/openapi.json").json()
    rota = esquema["paths"]["/api/agente"]["post"]
    assert rota["summary"] == "Tarefa para o agente de pesquisa no acervo"
    assert "RespostaAgente" in json.dumps(rota)


def test_logs_json_da_rota_sem_a_tarefa(sem_chave: Settings, capsys) -> None:
    # Os logs saem em JSON no stdout, como o CloudWatch recebe.
    _post(sem_chave, {"tarefa": TAREFA}, headers={"X-Request-ID": "agente1"})
    eventos = [json.loads(linha) for linha in capsys.readouterr().out.splitlines() if linha.startswith("{")]
    eventos = [e for e in eventos if e.get("request_id") == "agente1"]
    passos = [e for e in eventos if e["msg"] == "agente_ferramenta"]
    assert [e["passo"] for e in passos] == [1, 2, 3, 4]
    assert passos[1]["argumentos"] == {"infracao_caracteres": 24}
    resumo = next(e for e in eventos if e["msg"] == "agente")
    assert (resumo["modo"], resumo["passos"], resumo["caracteres"]) == ("roteiro", 4, len(TAREFA))
    assert eventos[-1]["msg"] == "requisicao"
    assert TAREFA not in json.dumps(eventos, ensure_ascii=False)
