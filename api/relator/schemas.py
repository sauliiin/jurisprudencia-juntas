"""Entrada e saída das rotas /api/relator/*."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

# Limites do texto enviado ao modelo: o Groq gratuito aceita 8.000 tokens por minuto, e 20 mil
# caracteres em português dão cerca de 5 mil tokens.
MAX_DEFESA = 20_000
MAX_CONSIDERACOES = 10_000

MotivoOcultar = Literal["denunciante", "fiscal", "servidor"]
TipoArgumento = Literal["merito", "formal", "prazo", "pessoal", "pedido"]


class AutoLido(BaseModel):
    reconhecido: bool = Field(description="false: o PDF não parece um auto do SIF; os campos vêm vazios.")
    formato: Literal["legado", "novo", "desconhecido"]
    numero_auto: str
    infracao: str
    dispositivo_legal_transgredido: str
    lei: str
    local_constatacao: str
    data_lavratura: date | None = Field(description="Data da constatação (ou da vistoria, no SIF legado).")
    prazo_defesa_dias: int | None = Field(description="Prazo de defesa impresso no auto.")


class TrechoOcultar(BaseModel):
    trecho: Annotated[str, StringConstraints(min_length=1, max_length=500)] = Field(
        description="Trecho exato do texto, para o relator conferir antes de ocultar."
    )
    motivo: MotivoOcultar


class RelatorioLido(BaseModel):
    reconhecido: bool = Field(description="false: o PDF não parece um relatório de vistoria.")
    consideracoes_fiscais: str = Field(description="Considerações com o nome do fiscal trocado por XXXXXX.")
    autos_lavrados: list[str]
    trechos_sugeridos: list[TrechoOcultar] = Field(
        description="Nome do contato (em geral, o denunciante) onde aparece nas considerações."
    )


class PedidoAnonimizar(BaseModel):
    texto: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_CONSIDERACOES)]


class RespostaAnonimizar(BaseModel):
    texto: str = Field(description="O texto com CPF, CNPJ, telefone e e-mail já mascarados.")
    ocultar: list[TrechoOcultar] = Field(description="Trechos sugeridos; todos existem em `texto`.")


class PedidoResumo(BaseModel):
    defesa: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_DEFESA)]
    consideracoes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_CONSIDERACOES)] = Field(
        default="", description="Considerações fiscais, só como contexto; não entram no resumo."
    )


class Argumento(BaseModel):
    texto: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    tipo: TipoArgumento


class RespostaResumo(BaseModel):
    argumentos: list[Argumento]
    observacao: str | None = Field(
        default=None, description="Aviso ao relator: texto que não é defesa, ilegível ou com instruções à IA."
    )
