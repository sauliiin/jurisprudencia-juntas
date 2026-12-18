"""Configuração por variáveis de ambiente (prefixo JURIS_), com padrões para rodar local."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

RAIZ = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="JURIS_", env_file=".env.api", extra="ignore")

    indice: Path = Field(
        default=RAIZ / "indice_publico.db",
        description="Índice SQLite público, gerado por `python -m api.indice` a partir do JSONL mascarado.",
    )
    site_dir: Path = Field(default=RAIZ / "site_publico", description="Arquivos estáticos do site.")
    dados_dir: Path = Field(default=RAIZ / "site_data", description="Acervos JSONL e modelo da IA.")
    arquivos_dir: Path | None = Field(
        default=None,
        description=(
            "Pasta com os arquivos originais das decisões. Sem ela, /api/file responde 404: "
            "os originais trazem nomes que o acervo público mascara."
        ),
    )
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=list, description="Origens liberadas no CORS (JSON ou separadas por vírgula)."
    )
    host: str = "127.0.0.1"
    port: int = 8000
    workers: int = Field(default=1, ge=1, description="Processos do uvicorn.")
    max_limit: int = Field(default=100, ge=1, description="Máximo de resultados por página.")
    log_level: str = "INFO"
    servir_site: bool = Field(default=True, description="Serve site_publico/ e site_data/ junto com a API.")

    # Perguntas sobre o Entendimento das Juntas (/api/perguntar).
    entendimento: Path | None = Field(
        default=None,
        description=(
            "Tópicos do Entendimento das Juntas, gerados por `python -m api.entendimento`. "
            "Vazio: dados_dir/entendimento.json."
        ),
    )
    legislacao: Path | None = Field(
        default=None,
        description="Legislação dividida em artigos (o JSONL do site). Vazio: dados_dir/legislacao.jsonl.",
    )
    llm_url: str = Field(
        default="https://api.groq.com/openai/v1/chat/completions",
        description="Endpoint de chat no formato da OpenAI (Groq, Gemini, OpenRouter, Cloudflare...).",
    )
    llm_modelo: str = Field(default="qwen/qwen3.8-27b", description="Modelo usado no endpoint.")
    llm_api_key: SecretStr | None = Field(default=None, description="Chave do serviço de IA (uso local).")
    llm_api_key_ssm: str | None = Field(
        default=None, description="Nome do parâmetro SecureString do SSM com a chave (uso no Lambda)."
    )
    llm_timeout: float = Field(default=12.0, gt=0, description="Segundos de espera pelo modelo.")
    llm_max_chars: int = Field(
        default=6000, ge=500, description="Máximo de caracteres do Entendimento enviados por pergunta."
    )

    # Agente (/api/agente): o modelo decide quais ferramentas de leitura usar, em vários passos.
    agente_modelo: str | None = Field(
        default=None,
        description="Modelo do agente; precisa aceitar tool calling (`tools`). Vazio: o de llm_modelo.",
    )
    agente_modelo_reserva: str = Field(
        default="openai/gpt-oss-120b",
        description=(
            "Modelo que assume, no mesmo endpoint e com a mesma chave, quando o do agente atinge o limite de uso "
            "(HTTP 429) ou falha no servidor (5xx); no Groq, cada modelo tem a sua cota. Vazio: sem reserva."
        ),
    )
    agente_max_passos: int = Field(default=6, ge=1, le=20, description="Máximo de chamadas de ferramenta por tarefa.")
    agente_tempo: float = Field(
        default=24.0, gt=0, description="Segundos para uma tarefa inteira (o Lambda corta em 29, o API Gateway em 30)."
    )
    agente_max_chars: int = Field(
        default=6000, ge=500, description="Máximo de caracteres de cada resultado de ferramenta enviado ao modelo."
    )

    # Relator assistente (/api/relator/*): PDFs lidos em memória e o modelo para ocultar e resumir.
    relator_pdf_max_bytes: int = Field(
        default=4_000_000,
        ge=100_000,
        description="Tamanho máximo do PDF; o Lambda recebe até 6 MB, e o PDF chega em base64 (+33%).",
    )
    relator_tempo: float = Field(
        default=24.0, gt=0, description="Segundos para a resposta do modelo, com o reserva incluído."
    )

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _separar_origens(cls, valor: object) -> object:
        # Aceita '["https://a.com"]' ou "https://a.com,https://b.com".
        if isinstance(valor, str):
            if valor.strip().startswith("["):
                return json.loads(valor)
            return [origem.strip() for origem in valor.split(",") if origem.strip()]
        return valor


@lru_cache
def get_settings() -> Settings:
    return Settings()
