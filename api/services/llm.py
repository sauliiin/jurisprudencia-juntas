"""Cliente do modelo de linguagem: endpoint de chat no formato da OpenAI (Groq, Gemini, OpenRouter...).

Usado pelo "Pergunte ao Entendimento" (api/services/pergunta.py) e pelo agente (api/agente/).
Só biblioteca padrão: o pacote do Lambda não leva SDK de nenhum provedor.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Any

from api import __version__
from api.config import Settings

log = logging.getLogger("api")


class ModeloIndisponivel(RuntimeError):
    """O serviço de IA não respondeu (sem chave, limite esgotado, erro ou demora)."""

    def __init__(
        self, motivo: str, status: int | None = None, espera: float | None = None, codigo: str | None = None
    ) -> None:
        super().__init__(motivo)
        self.status = status
        # Segundos que o provedor pede para esperar (cabeçalho retry-after do HTTP 429).
        self.espera = espera
        # error.code do corpo do erro, como o Groq manda ("tool_use_failed", "rate_limit_exceeded").
        self.codigo = codigo


def _codigo_do_erro(exc: urllib.error.HTTPError) -> str | None:
    try:
        corpo = json.loads(exc.read(4096).decode("utf-8"))
        codigo = corpo["error"]["code"]
    except Exception:  # corpo vazio, não JSON, sem error.code
        return None
    return codigo if isinstance(codigo, str) else None


def _segundos(valor: str | None) -> float | None:
    try:
        return float(valor) if valor is not None else None
    except ValueError:
        return None


_chave_cache: dict[str, str] = {}


def chave_da_api(settings: Settings) -> str | None:
    """A chave do serviço: variável de ambiente (local) ou parâmetro SecureString do SSM (Lambda)."""
    if settings.llm_api_key:
        return settings.llm_api_key.get_secret_value() or None
    nome = settings.llm_api_key_ssm
    if not nome:
        return None
    if nome not in _chave_cache:
        try:
            import boto3  # já vem no runtime Python do Lambda

            resposta = boto3.client("ssm").get_parameter(Name=nome, WithDecryption=True)
            _chave_cache[nome] = resposta["Parameter"]["Value"]
        except Exception as exc:  # parâmetro inexistente, sem permissão, sem rede
            log.warning("chave_llm_indisponivel", extra={"detalhe": type(exc).__name__})
            return None
    return _chave_cache[nome]


def postar_chat(settings: Settings, chave: str, pedido: dict[str, Any], timeout: float) -> dict[str, Any]:
    """POST em settings.llm_url com o pedido (model, messages...) e a resposta em JSON."""
    req = urllib.request.Request(
        settings.llm_url,
        data=json.dumps(pedido).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {chave}",
            "Content-Type": "application/json",
            # Alguns provedores recusam o User-Agent padrão do urllib.
            "User-Agent": f"omniai-jurisprudencia/{__version__}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            dados = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        espera = _segundos(exc.headers.get("retry-after")) if exc.headers else None
        codigo = _codigo_do_erro(exc)
        raise ModeloIndisponivel(f"HTTP {exc.code}", status=exc.code, espera=espera, codigo=codigo) from exc
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise ModeloIndisponivel(type(exc).__name__) from exc
    if not isinstance(dados, dict):
        raise ModeloIndisponivel("resposta sem JSON de objeto")
    return dados


def mensagem(dados: dict[str, Any]) -> dict[str, Any]:
    """A mensagem da primeira escolha (choices[0].message) de uma resposta do chat."""
    try:
        msg = dados["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ModeloIndisponivel("resposta sem mensagem") from exc
    if not isinstance(msg, dict):
        raise ModeloIndisponivel("resposta sem mensagem")
    return msg
