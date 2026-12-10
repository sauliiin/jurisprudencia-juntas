"""Servidor MCP (stdio) com as quatro ferramentas somente leitura do agente.

São as mesmas funções de api/agente/ferramentas.py, com a mesma assinatura (dela sai o schema),
a mesma validação e o mesmo log. Aqui não há modelo de linguagem: quem decide quais ferramentas
chamar é o cliente (o Claude). Os números [n] das fontes valem para a sessão inteira.

    python -m mcp_server
"""

from __future__ import annotations

import functools
import logging
import sys
from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from api import __version__
from api.agente.ferramentas import NOMES, Ferramentas, descricao
from api.config import Settings, get_settings
from api.logs import FormatoJson

INSTRUCOES = """Acervo público das Juntas Integradas de Julgamento Fiscal de Belo Horizonte: ~12 mil decisões \
(1ª e 2ª instância), o Entendimento das Juntas (Vade Mecum 2026) e a legislação municipal que elas aplicam, em \
artigos vigentes. Todas as ferramentas só leem. Use contar_resultados para números (contagem exata nos dados), \
buscar_decisoes para exemplos, buscar_entendimento para a posição consolidada e buscar_legislacao para a base \
legal. Cite as fontes pelo número n que vem em cada resultado."""

SOMENTE_LEITURA = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)


def _ferramenta(ferramentas: Ferramentas, nome: str) -> Callable[..., dict[str, Any]]:
    """A ferramenta com a assinatura do método (o MCP tira dela o schema), executada por `executar`."""
    metodo = getattr(ferramentas, nome)

    @functools.wraps(metodo)
    def chamar(**argumentos: Any) -> dict[str, Any]:
        obs = ferramentas.executar(nome, argumentos)
        if obs.erro:
            raise ToolError(obs.erro)
        return obs.dados

    return chamar


def criar_servidor(settings: Settings | None = None) -> MCPServer:
    ferramentas = Ferramentas(settings or get_settings())
    servidor: MCPServer = MCPServer(
        name="omniai-jurisprudencia",
        title="OmniAI · Jurisprudência",
        version=__version__,
        instructions=INSTRUCOES,
    )
    for nome in NOMES:
        servidor.add_tool(
            _ferramenta(ferramentas, nome), name=nome, description=descricao(nome), annotations=SOMENTE_LEITURA
        )
    return servidor


def configurar_logs(nivel: str) -> None:
    """Logs JSON no stderr: no transporte stdio, o stdout é o canal do protocolo."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(FormatoJson())
    raiz = logging.getLogger()
    raiz.handlers[:] = [handler]
    raiz.setLevel(nivel.upper())


def main() -> None:
    settings = get_settings()
    configurar_logs(settings.log_level)
    criar_servidor(settings).run("stdio")
