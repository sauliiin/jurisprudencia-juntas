"""Servidor MCP: as mesmas ferramentas do agente, somente leitura, pelo SDK e por stdio (como o Claude Code)."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.server.mcpserver.exceptions import ToolError

from api.agente.ferramentas import NOMES, definicoes, descricao
from api.config import Settings
from api.services import legislacao, pergunta
from mcp_server import servidor

RAIZ = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _limpa_caches():
    legislacao._carregar.cache_clear()
    pergunta._carregar.cache_clear()
    yield
    legislacao._carregar.cache_clear()
    pergunta._carregar.cache_clear()


def test_lista_as_quatro_ferramentas_somente_leitura(settings: Settings) -> None:
    ferramentas = asyncio.run(servidor.criar_servidor(settings).list_tools())
    assert [f.name for f in ferramentas] == list(NOMES)
    schemas = {d["function"]["name"]: d["function"]["parameters"] for d in definicoes()}
    for f in ferramentas:
        assert f.description == descricao(f.name)
        assert f.annotations.read_only_hint is True
        assert f.annotations.destructive_hint is False
        # O mesmo schema do tool calling do agente: uma definição só.
        assert set(f.input_schema["properties"]) == set(schemas[f.name]["properties"])
        assert f.input_schema.get("required") == schemas[f.name].get("required")


def test_chama_uma_ferramenta(settings: Settings) -> None:
    resultado = asyncio.run(servidor.criar_servidor(settings).call_tool("contar_resultados", {"infracao": "obra"}))
    assert resultado.is_error is False
    assert resultado.structured_content["total"] == 3
    assert json.loads(resultado.content[0].text)["n"] == 1


def test_erro_da_ferramenta_vai_para_o_cliente(settings: Settings) -> None:
    with pytest.raises(ToolError, match="Informe a norma"):
        asyncio.run(servidor.criar_servidor(settings).call_tool("buscar_legislacao", {"artigo": "5"}))


def test_fontes_numeradas_na_sessao(settings: Settings) -> None:
    mcp = servidor.criar_servidor(settings)

    async def duas_chamadas() -> tuple[dict, dict]:
        a = await mcp.call_tool("buscar_entendimento", {"consulta": "dupla visita"})
        b = await mcp.call_tool("contar_resultados", {"infracao": "obra sem alvará"})
        return a.structured_content, b.structured_content

    entendimento, contagem = asyncio.run(duas_chamadas())
    assert entendimento["topicos"][0]["n"] == 1
    assert contagem["n"] == 2


def test_logs_vao_para_o_stderr(monkeypatch: pytest.MonkeyPatch) -> None:
    saida, erro = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", saida)
    monkeypatch.setattr(sys, "stderr", erro)
    raiz = logging.getLogger()
    antes = raiz.handlers[:], raiz.level
    try:
        servidor.configurar_logs("INFO")
        logging.getLogger("api").info("teste_mcp", extra={"x": 1})
    finally:
        raiz.handlers[:], nivel = antes
        raiz.setLevel(nivel)
    assert saida.getvalue() == ""
    assert json.loads(erro.getvalue())["msg"] == "teste_mcp"


def test_servidor_por_stdio(pasta_dados: Path) -> None:
    """Sobe `python -m mcp_server` e conversa pelo protocolo, como o Claude Code ou o Claude Desktop."""
    parametros = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_server"],
        cwd=str(RAIZ),
        env={
            "JURIS_INDICE": str(pasta_dados / "indice_publico.db"),
            "JURIS_DADOS_DIR": str(pasta_dados / "dados"),
            "JURIS_LOG_LEVEL": "WARNING",
        },
    )

    async def conversar() -> tuple[str, list[str], dict]:
        async with stdio_client(parametros) as (leitura, escrita), ClientSession(leitura, escrita) as sessao:
            inicio = await sessao.initialize()
            ferramentas = await sessao.list_tools()
            resultado = await sessao.call_tool("contar_resultados", {"infracao": "obra sem alvará"})
            return inicio.server_info.name, [f.name for f in ferramentas.tools], resultado.structured_content

    nome, ferramentas, contagem = asyncio.run(asyncio.wait_for(conversar(), timeout=60))
    assert nome == "omniai-jurisprudencia"
    assert ferramentas == list(NOMES)
    assert (contagem["total"], contagem["sem_resultado"]) == (3, 1)
