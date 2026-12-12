"""Modelos das respostas. Os campos são os que o site (site_publico/app.js) já usa."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints

Instancia = Literal["todas", "1a_instancia", "2a_instancia"]
# Grupos de api/services/resultados.py (GRUPOS): deferido inclui o parcial; nao_conhecido, o extinto.
GrupoResultado = Literal["todos", "deferido", "indeferido", "nao_conhecido", "diligencia"]
ModoBusca = Literal["phrase", "words", "any"]
Ordem = Literal["relevancia", "recentes", "antigas"]
Mes = Literal[
    "",
    "janeiro",
    "fevereiro",
    "março",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
]


class Stats(BaseModel):
    votos: int = Field(description="Decisões no índice.")
    autos: int = Field(description="Autos de infração citados nas decisões.")
    pulados: int = Field(description="Documentos descartados pelo pipeline (não são decisões).")


class Auto(BaseModel):
    numero: str
    infracao: str = ""
    dispositivo_legal_transgredido: str = ""
    local_constatacao: str = ""
    lei: str = ""
    pdf_encontrado: bool = False


class VotoBase(BaseModel):
    file_id: str
    nome_arquivo: str = Field(description="Nome do arquivo, com o autuado já mascarado.")
    instancia: str
    decisao_instancia: str
    protocolo: str = ""
    assunto: str = ""
    data: str | None = Field(default=None, description="Data da decisão (AAAA-MM-DD), lida do texto.")
    resultado: str | None = Field(default=None, description="Resultado lido do dispositivo pelo modelo do site.")
    ext: str = ""
    file_url: str
    drive_file_id_publico: str | None = None
    drive_view_url: str | None = None
    drive_preview_url: str | None = None
    autos: list[Auto] = Field(default_factory=list)


class ItemBusca(VotoBase):
    trecho: str = Field(description="Trecho com os termos entre <mark>.")
    rank: float = Field(description="BM25 do FTS5 (menor = mais relevante); 0 sem consulta.")


class ResultadoBusca(BaseModel):
    items: list[ItemBusca]
    total: int
    limit: int
    offset: int


class Voto(VotoBase):
    texto_preview: str = Field(description="Texto integral da decisão, mascarado.")


class Health(BaseModel):
    status: Literal["ok", "degradado"]
    indice: bool = Field(description="Se o índice SQLite está acessível.")
    votos: int | None = None
    versao: str


class FonteEntendimento(BaseModel):
    n: int = Field(description="Número usado nas citações da resposta ([1], [2]...).")
    titulo: str = Field(description="Capítulo e tópicos do Entendimento, do mais geral ao mais específico.")
    texto: str = Field(description="Texto integral do tópico.")


class DocumentoEntendimento(BaseModel):
    arquivo: str
    link: str | None = Field(default=None, description="Documento original no Google Drive.")
    modificado_em: str | None = None


class RespostaPergunta(BaseModel):
    pergunta: str
    resposta: str | None = Field(
        description="Texto do modelo, com as citações [n] já conferidas; null se o modelo não respondeu."
    )
    aviso: str | None = Field(default=None, description="Observação para quem perguntou (sem tópico, sem IA...).")
    modelo: str | None = Field(default=None, description="Modelo que escreveu a resposta.")
    documento: DocumentoEntendimento
    fontes: list[FonteEntendimento] = Field(description="Tópicos consultados, na ordem das citações.")


class DetalheErro(BaseModel):
    codigo: str
    mensagem: str
    detalhes: list[dict] | None = None
    request_id: str | None = None


class Erro(BaseModel):
    erro: DetalheErro


# ---------- Agente (/api/agente) ----------


class PedidoAgente(BaseModel):
    tarefa: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=10, max_length=1000),
        Field(
            description="A tarefa, em português.",
            examples=[
                "Analise o auto de infração por obra sem alvará e diga como as Juntas costumam julgar, "
                "com a base legal."
            ],
        ),
    ]
    rastro: bool = Field(default=False, description="Inclui o rastro de cada passo (modelo e ferramentas).")


class FonteAgente(BaseModel):
    n: int = Field(description="Número usado nas citações da resposta ([1], [2]...).")
    tipo: Literal["decisao", "entendimento", "legislacao", "contagem"]
    id: str = Field(description="file_id da decisão, título do tópico, arquivo#artigo ou a chave da contagem.")
    titulo: str
    texto: str = Field(description="O que a ferramenta trouxe: trecho da decisão, tópico ou artigo vigente inteiro.")
    link: str | None = Field(default=None, description="Decisão no site, documento ou norma no Google Drive.")
    citada: bool = Field(description="Se a resposta cita esta fonte.")


class InfracaoContada(BaseModel):
    infracao: str
    decisoes: int


class ContagemResultados(BaseModel):
    total: int = Field(description="Decisões com a infração (cada decisão conta uma vez).")
    sem_resultado: int = Field(description="Decisões cujo resultado a regra de leitura não identificou.")
    por_resultado: dict[str, int] = Field(description="Categorias originais, todas, mesmo com zero.")
    por_efeito: dict[str, int] = Field(description="Efeito no auto, pela tabela de api/services/resultados.py.")


class Contagem(ContagemResultados):
    n: int = Field(description="Número da contagem nas citações.")
    consulta: str
    instancia: str
    infracoes: list[InfracaoContada] = Field(description="As infrações dos autos que entraram na conta.")
    parecidas: list[InfracaoContada] = Field(default_factory=list)
    por_instancia: dict[str, ContagemResultados]


class Citacoes(BaseModel):
    validas: int = Field(description="Citações [n] mantidas: cada uma aponta para uma fonte consultada.")
    removidas: int = Field(description="Citações retiradas por não corresponderem a nenhuma fonte.")
    citadas: list[int]
    numeros_nao_conferidos: list[int] = Field(
        description="Números de frases que citam uma contagem e não aparecem nela (para conferir)."
    )


class PassoAgente(BaseModel):
    n: int
    tipo: Literal["modelo", "ferramenta"]
    duracao_ms: float
    ferramenta: str | None = None
    argumentos: dict[str, Any] | None = None
    resultados: int | None = None
    erro: str | None = None
    nota: str | None = Field(default=None, description="O que o modelo escreveu junto com o pedido de ferramentas.")
    pedidas: list[str] | None = Field(default=None, description="Ferramentas que o modelo pediu nesta chamada.")
    tokens: int | None = None
    modelo: str | None = Field(default=None, description="Modelo chamado neste passo.")


class RespostaAgente(BaseModel):
    tarefa: str
    resposta: str | None = Field(description="Texto final, com as citações [n] já conferidas; null sem IA.")
    aviso: str | None = Field(default=None, description="Limite atingido, IA indisponível, citação retirada...")
    modelo: str | None = Field(default=None, description="O modelo que respondeu por último.")
    modelos: list[str] = Field(
        default_factory=list, description="Modelos que responderam, na ordem; dois quando o reserva assumiu."
    )
    modo: Literal["agente", "roteiro"] = Field(
        description="agente: o modelo escolheu as ferramentas; roteiro: o código escolheu (sem tool calling)."
    )
    motivo: Literal["ok", "limite_passos", "limite_tempo", "sem_chave", "modelo_indisponivel", "ferramentas_recusadas"]
    passos: int = Field(description="Chamadas de ferramenta.")
    chamadas_modelo: int
    citacoes: Citacoes
    fontes: list[FonteAgente] = Field(description="Tudo o que as ferramentas trouxeram, na ordem dos números.")
    contagens: list[Contagem] = Field(description="Contagens exatas, feitas nos dados.")
    rastro: list[PassoAgente] | None = Field(default=None, description="Cada passo, se o pedido trouxe rastro=true.")
    duracao_ms: float
