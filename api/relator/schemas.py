"""Entrada e saída das rotas /api/relator/*."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, Field, SecretStr, StringConstraints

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
    prazo_cumprimento_dias: int | None = Field(
        default=None, description="Prazo para cumprimento das exigências; só no auto de notificação (AN); 0 = imediato."
    )


class TrechoOcultar(BaseModel):
    trecho: Annotated[str, StringConstraints(min_length=1, max_length=500)] = Field(
        description="Trecho exato do texto, para o relator conferir antes de ocultar."
    )
    motivo: MotivoOcultar


class RelatorioLido(BaseModel):
    reconhecido: bool = Field(description="false: o PDF não parece um relatório de vistoria.")
    consideracoes_fiscais: str = Field(description="Considerações fiscais como estão no relatório.")
    fiscal: str | None = Field(
        default=None, description="Fiscal responsável pela vistoria, só o nome (sem a matrícula do legado)."
    )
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


# ---------- Mérito: precedentes e fundamentação ----------

Pedido = Literal["cancelamento", "prazo", "ambos"]
Alvo = Literal["cancelamento", "prazo"]
Decisao = Literal["acolher", "rejeitar"]
Resultado = Literal["deferido", "indeferido", "nao_conhecido"]
MAX_ARGUMENTOS = 8


class PrecedenteCitado(BaseModel):
    id: str = Field(description="Identificador usado pelo modelo (P1, P2...).")
    file_id: str
    protocolo: str
    data: str | None
    desfecho: Literal["cancelado", "mantido", "prorrogado", "prazo negado"]
    trecho: str = Field(description="Início da análise de mérito do voto.")
    consideracoes: str = Field(default="", description="Início das considerações fiscais do voto, se houver.")
    drive_view_url: str | None


class ArgumentoComum(BaseModel):
    tipo: str
    rotulo: str
    votos: int = Field(description="Votos da base com esse argumento.")
    acolhidos: int = Field(description="Quantos desses cancelaram o auto ou prorrogaram o prazo.")
    exemplo: PrecedenteCitado | None


class Painel(BaseModel):
    alvo: Alvo
    votos: int = Field(description="Votos com o mesmo pedido e a mesma infração.")
    acolhidos: int
    dias_mais_comuns: int | None = Field(description="Prorrogação mais concedida, em dias (só para prazo).")
    argumentos: list[ArgumentoComum]


class CasoPrecedente(BaseModel):
    file_id: str
    protocolo: str
    data: str | None
    resultado: str | None = Field(description="Resultado como aparece no site do acervo.")
    grupo: Resultado
    drive_view_url: str | None


class Contagem(BaseModel):
    deferido: int
    indeferido: int
    nao_conhecido: int


class RespostaPrecedentes(BaseModel):
    contagem: Contagem = Field(description="Votos com o mesmo pedido e a mesma infração, por resultado.")
    filtro: Resultado | None
    total: int = Field(description="Votos no filtro escolhido (todos, se nenhum).")
    casos: list[CasoPrecedente] = Field(description="Uma página do filtro, dos mais recentes.")
    paineis: list[Painel] = Field(description="Por alvo do pedido: quantos acolheram e os argumentos mais comuns.")


class PedidoFundamentos(BaseModel):
    infracao: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]
    pedido: Pedido
    argumentos: Annotated[
        list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1500)]],
        Field(min_length=1, max_length=MAX_ARGUMENTOS),
    ]
    consideracoes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_CONSIDERACOES)] = ""


class ArgumentoAnalisado(BaseModel):
    n: int
    argumento: str
    alvo: Alvo = Field(description="O que o argumento sustenta: o cancelamento ou o prazo.")
    tipos: list[str]
    igual: bool = Field(description="Há votos com argumento igual na mesma infração.")
    enviado: bool = Field(description="Foi ao modelo: com precedente igual e entre os de mais votos iguais.")
    precedentes: int = Field(description="Votos com argumento igual.")
    acolhidos: int
    enfrentado: bool = Field(description="O texto trata deste argumento.")


class DecisaoDoPedido(BaseModel):
    alvo: Alvo
    votos: int = Field(description="Votos com o mesmo pedido e a mesma infração.")
    acolhidos: int
    semelhantes: int = Field(description="Votos com as considerações fiscais mais parecidas (até 15).")
    semelhantes_acolhidos: int
    tendencia: Decisao = Field(description="A maioria dos mais parecidos (calculada em código).")
    decisao: Decisao
    diverge: bool = Field(description="A decisão sugerida contraria a maioria.")


class Sugestao(BaseModel):
    cancelar: bool
    prorrogar: bool
    dias: int | None


class RespostaFundamentos(BaseModel):
    texto: str = Field(description="A fundamentação num único bloco; parágrafos separados por linha em branco.")
    decisoes: list[DecisaoDoPedido]
    motivo_divergencia: str | None
    argumentos: list[ArgumentoAnalisado]
    fontes: list[PrecedenteCitado]
    vade_mecum: list[str] = Field(description="Tópicos do Vade Mecum enviados ao modelo.")
    sugestao: Sugestao
    aviso: str | None = None


class PedidoSif(BaseModel):
    """Login de servidor no SIF e os autos a buscar. A senha é usada só nesta busca."""

    usuario: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    senha: Annotated[SecretStr, Field(min_length=1, max_length=200)]
    autos: Annotated[
        list[Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True)]],
        Field(min_length=1, max_length=10),
    ]


class AutoDoSif(BaseModel):
    numero: str
    encontrado: bool
    auto: AutoLido | None = Field(default=None, description="Campos do PDF do auto, como em /auto.")
    consideracoes_fiscais: str | None = Field(default=None, description="Da vistoria do SIF novo ou do legado.")
    trechos_sugeridos: list[TrechoOcultar] = Field(default_factory=list)
    fiscal: str | None = Field(default=None, description="Fiscal responsável, do Relatório de Vistoria.")
    data_ciencia: str | None = Field(default=None, description="AAAA-MM-DD, como o SIF registra.")
    forma_ciencia: str | None = Field(default=None, description='Como o SIF registra, por exemplo "Publicado".')
    erro: str | None = None


class RespostaSif(BaseModel):
    autos: list[AutoDoSif]
