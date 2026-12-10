"""/api/agente: tarefa em português resolvida pelo agente, com as ferramentas somente leitura do acervo."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from api.agente import loop
from api.config import Settings, get_settings
from api.schemas import Erro, PedidoAgente, RespostaAgente

router = APIRouter(prefix="/api", tags=["agente"])


@router.post(
    "/agente",
    response_model=RespostaAgente,
    summary="Tarefa para o agente de pesquisa no acervo",
    responses={422: {"model": Erro}},
)
def agente(pedido: PedidoAgente, settings: Annotated[Settings, Depends(get_settings)]) -> dict[str, Any]:
    """O modelo decide quais ferramentas usar (decisões, Entendimento, legislação, contagem), em até
    `JURIS_AGENTE_MAX_PASSOS` passos e `JURIS_AGENTE_TEMPO` segundos, e responde citando [n]. O código
    confere cada citação e cada número das contagens. Sem o modelo, devolve o que as ferramentas acharam."""
    return loop.executar_tarefa(pedido.tarefa, settings, rastro=pedido.rastro)
