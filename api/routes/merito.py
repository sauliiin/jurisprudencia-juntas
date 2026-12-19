"""/api/relator/precedentes e /api/relator/fundamentos: o mérito a partir dos precedentes.

Ficam na API do acervo, que tem o índice (tabela `merito`); as outras rotas do relator, que leem
PDFs, ficam numa função à parte.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from api.config import Settings, get_settings
from api.db import Db
from api.relator import merito
from api.relator.schemas import Pedido, PedidoFundamentos, RespostaFundamentos, RespostaPrecedentes, Resultado
from api.schemas import Erro

router = APIRouter(prefix="/api/relator", tags=["relator"])


@router.get(
    "/precedentes",
    response_model=RespostaPrecedentes,
    summary="Precedentes com o mesmo pedido e a mesma infração: contagem, argumentos comuns e os mais recentes",
    responses={422: {"model": Erro}},
)
def precedentes(
    db: Db,
    infracao: Annotated[str, Query(min_length=3, max_length=1000, description="Infração, como no auto.")],
    pedido: Annotated[Pedido, Query(description="cancelamento, prazo ou ambos, lido do assunto.")],
    resultado: Annotated[Resultado | None, Query(description="Filtro da lista; vazio, todos.")] = None,
    inicio: Annotated[int, Query(ge=0, le=10_000)] = 0,
    limite: Annotated[int, Query(ge=1, le=50)] = merito.CASOS,
) -> RespostaPrecedentes:
    return merito.precedentes(db, infracao, pedido, resultado, inicio, limite)


@router.post(
    "/fundamentos",
    response_model=RespostaFundamentos,
    summary="Decisão sugerida e fundamentação para cada argumento, a partir dos precedentes",
    responses={422: {"model": Erro}, 503: {"model": Erro}},
)
def fundamentos(
    pedido: PedidoFundamentos, db: Db, settings: Annotated[Settings, Depends(get_settings)]
) -> RespostaFundamentos:
    return merito.fundamentar(db, settings, pedido)
