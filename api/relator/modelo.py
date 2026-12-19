"""Chamada ao modelo de linguagem e máscara de dados pessoais, comuns às rotas do relator.

Não depende do autos_pbh: a API do acervo (rota de fundamentos) também usa este módulo.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from api.config import Settings
from api.services import llm
from api.services.llm import ModeloIndisponivel

log = logging.getLogger("api")

# Abaixo disso, o modelo reserva não tem tempo de responder.
TEMPO_MINIMO = 4.0

# ---------- Máscara de dados pessoais (antes de qualquer texto ir ao modelo) ----------

_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
# Colados em letra, ponto ou barra, são outra coisa: número do auto (20260000001AI), processo.
_CNPJ = re.compile(r"(?<![\w./-])\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}(?![\w/-])")
_CPF = re.compile(r"(?<![\w./-])\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?![\w/-])")
# (31) 99999-9999, 31 3333-4444, 99999 9999, 3333-4444. Números colados em ponto ou barra (processo,
# índice cadastral) não são telefone.
_TELEFONE = re.compile(r"(?<![\w./-])(?:\(?\d{2}\)?\s?)?(?:9\s?)?\d{4}[-\s]\d{4}(?![\w/-])")
_MASCARAS = ((_EMAIL, "[E-MAIL]"), (_CNPJ, "[CNPJ]"), (_CPF, "[CPF]"), (_TELEFONE, "[TELEFONE]"))


def mascarar(texto: str) -> str:
    """Troca e-mail, CNPJ, CPF e telefone por marcadores ([CPF]...), nessa ordem."""
    for padrao, marcador in _MASCARAS:
        texto = padrao.sub(marcador, texto)
    return texto


def json_da_resposta(conteudo: str) -> dict[str, Any]:
    """O objeto JSON da resposta, sem o "pensar em voz alta" (<think>) e sem cercas de código."""
    texto = re.sub(r"<think>.*?</think>", "", conteudo, flags=re.S)
    inicio, fim = texto.find("{"), texto.rfind("}")
    if inicio < 0 or fim < inicio:
        raise ModeloIndisponivel("resposta sem JSON")
    try:
        dados = json.loads(texto[inicio : fim + 1])
    except json.JSONDecodeError as exc:
        raise ModeloIndisponivel("resposta com JSON inválido") from exc
    if not isinstance(dados, dict):
        raise ModeloIndisponivel("resposta sem JSON de objeto")
    return dados


def chamar_modelo(settings: Settings, sistema: str, usuario: str, *, max_tokens: int = 2000) -> dict[str, Any]:
    """Pede JSON ao modelo; no limite de uso (429) ou erro do servidor (5xx), o reserva assume."""
    chave = llm.chave_da_api(settings)
    if not chave:
        raise ModeloIndisponivel("sem chave do serviço de IA")
    reserva = settings.agente_modelo_reserva.strip()
    modelos = [settings.llm_modelo] + ([reserva] if reserva and reserva != settings.llm_modelo else [])
    prazo = time.monotonic() + settings.relator_tempo
    for i, modelo in enumerate(modelos):
        pedido = {
            "model": modelo,
            "messages": [{"role": "system", "content": sistema}, {"role": "user", "content": usuario}],
            "temperature": 0,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
        }
        try:
            dados = llm.postar_chat(settings, chave, pedido, timeout=max(prazo - time.monotonic(), 1.0))
        except ModeloIndisponivel as exc:
            passageira = exc.status is not None and (exc.status == 429 or exc.status >= 500)
            ultimo = i == len(modelos) - 1
            if not passageira or ultimo or prazo - time.monotonic() < TEMPO_MINIMO:
                raise
            log.warning("relator_reserva", extra={"de": modelo, "para": modelos[i + 1], "erro": str(exc)})
            continue
        conteudo = llm.mensagem(dados).get("content")
        return json_da_resposta(conteudo if isinstance(conteudo, str) else "")
    raise ModeloIndisponivel("nenhum modelo configurado")  # pragma: no cover - a lista nunca é vazia
