"""/api/relator/*: apoio ao relator na minuta do voto de 1ª instância.

Os PDFs chegam no corpo da requisição (Content-Type: application/pdf), são lidos em memória e
descartados: nada é gravado, e o log da requisição só registra rota, status e duração.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from autos_pbh import PdfInvalido
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from api.config import Settings, get_settings
from api.relator import servico, sif
from api.relator.schemas import (
    AutoLido,
    PedidoAnonimizar,
    PedidoResumo,
    PedidoSif,
    RelatorioLido,
    RespostaAnonimizar,
    RespostaResumo,
    RespostaSif,
)
from api.schemas import Erro

router = APIRouter(prefix="/api/relator", tags=["relator"])

_CORPO_PDF: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}},
    }
}
_ERROS_PDF: dict[int | str, dict[str, Any]] = {
    413: {"model": Erro},
    415: {"model": Erro},
    422: {"model": Erro},
}
_ERROS_MODELO: dict[int | str, dict[str, Any]] = {422: {"model": Erro}, 503: {"model": Erro}}


async def _ler_pdf[T](request: Request, settings: Settings, leitor: Callable[[bytes], T]) -> T:
    tipo = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if tipo != "application/pdf":
        raise HTTPException(415, "Envie o PDF no corpo da requisição, com Content-Type: application/pdf.")
    limite = settings.relator_pdf_max_bytes
    declarado = request.headers.get("content-length", "")
    if declarado.isdigit() and int(declarado) > limite:
        raise HTTPException(413, f"O PDF passa de {limite // 1_000_000} MB.")
    conteudo = await request.body()
    if len(conteudo) > limite:
        raise HTTPException(413, f"O PDF passa de {limite // 1_000_000} MB.")
    try:
        return await run_in_threadpool(leitor, conteudo)
    except PdfInvalido as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post(
    "/auto",
    response_model=AutoLido,
    summary="Campos do PDF de um auto (SIF legado ou novo)",
    openapi_extra=_CORPO_PDF,
    responses=_ERROS_PDF,
)
async def ler_auto(request: Request, settings: Annotated[Settings, Depends(get_settings)]) -> AutoLido:
    """Número, infração, dispositivo, lei, local, data da lavratura e prazo de defesa impresso.
    PDF que não é auto: `reconhecido: false` e os campos vazios, para o relator preencher."""
    return await _ler_pdf(request, settings, servico.ler_auto_pdf)


@router.post(
    "/relatorio-vistoria",
    response_model=RelatorioLido,
    summary="Considerações fiscais do relatório de vistoria",
    openapi_extra=_CORPO_PDF,
    responses=_ERROS_PDF,
)
async def ler_relatorio(request: Request, settings: Annotated[Settings, Depends(get_settings)]) -> RelatorioLido:
    """Considerações fiscais, o fiscal responsável (só o nome) e o contato (em geral, o denunciante)
    como trecho sugerido para ocultar. Lê o relatório do SIF legado e do SIF novo."""
    return await _ler_pdf(request, settings, servico.ler_relatorio_pdf)


@router.post(
    "/anonimizar",
    response_model=RespostaAnonimizar,
    summary="Trechos a ocultar (denunciante, fiscal, servidor)",
    responses=_ERROS_MODELO,
)
def anonimizar(pedido: PedidoAnonimizar, settings: Annotated[Settings, Depends(get_settings)]) -> RespostaAnonimizar:
    """Mascara CPF, CNPJ, telefone e e-mail e pede ao modelo os trechos que identificam o denunciante,
    o fiscal ou outro servidor. Nenhum trecho é ocultado aqui: o relator confere cada um."""
    return servico.anonimizar(pedido.texto, settings)


@router.post(
    "/resumo",
    response_model=RespostaResumo,
    summary="Resumo dos argumentos da defesa",
    responses=_ERROS_MODELO,
)
def resumir(pedido: PedidoResumo, settings: Annotated[Settings, Depends(get_settings)]) -> RespostaResumo:
    """Argumentos e pedidos da defesa, em itens; a matéria pessoal vira um item só. O modelo não
    avalia mérito nem tempestividade."""
    return servico.resumir(pedido.defesa, pedido.consideracoes, settings)


@router.post(
    "/sif/autos",
    response_model=RespostaSif,
    summary="Autos e considerações fiscais buscados no SIF com o login do servidor",
    responses={401: {"model": Erro}, 422: {"model": Erro}, 502: {"model": Erro}},
)
def buscar_no_sif(pedido: PedidoSif) -> RespostaSif:
    """Faz o login de servidor na PBH com o usuário e a senha enviados (usados só nesta busca, nunca
    gravados) e busca cada auto em paralelo: os campos do PDF do auto, a data e a forma da ciência e
    as considerações fiscais da vistoria. Um auto com problema vem com `erro`, sem derrubar os outros."""
    invalidos = [n for n in pedido.autos if not sif.numero_valido(n)]
    if invalidos:
        raise HTTPException(
            422,
            f"Número de auto inválido: {', '.join(invalidos)}. O número tem 13 caracteres: 11 dígitos e 2 letras "
            "(ex.: 20260108588AT).",
        )
    try:
        autos = sif.buscar_autos(
            pedido.usuario,
            pedido.senha.get_secret_value(),
            pedido.autos,
            servico.ler_auto_pdf,
            servico.ler_relatorio_pdf,
        )
    except sif.LoginRecusado as exc:
        raise HTTPException(401, str(exc)) from exc
    except sif.ErroSif as exc:
        raise HTTPException(502, f"{exc} Tente de novo em instantes.") from exc
    except Exception as exc:
        raise HTTPException(502, "O SIF não respondeu. Tente de novo em instantes.") from exc
    return RespostaSif(autos=autos)
