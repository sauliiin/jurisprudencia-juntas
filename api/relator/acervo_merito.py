"""O que cada voto de 1ª instância do acervo diz sobre o mérito: pedido, argumentos, análise e desfecho.

Usado na montagem do índice (tabela `merito`), sem modelo de linguagem. Pedidos de prazo e de
cancelamento são separados antes de tudo: as Juntas decidem os dois de forma bem diferente (a
prorrogação é concedida com muito mais frequência que o cancelamento), e misturá-los distorce a
estatística dos precedentes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

from api.relator.argumentos import classificar, normalizar

Pedido = Literal["cancelamento", "prazo", "ambos"]

_PRAZO = re.compile(r"prorroga|dilac|dilat|\bprazo")
_CANCELAMENTO = re.compile(r"cance?l|canceam|anula|nulidade|insubsist")
# Texto extraído com cada letra repetida ("pprroorrooggaaççããoo"), visto em alguns PDFs.
_DOBRADO = re.compile(r"(\w)\1")

# "que fez constar o seguinte em suas considerações fiscais:" até a defesa; às vezes quebra a linha no meio.
_CONSIDERACOES = re.compile(r"considera[çc][õo]es\s+fiscais\s*:?\s*(.*?)\s*Em sua defesa", re.S | re.I)
# Bastam para achar casos parecidos: o começo das considerações descreve o que foi constatado.
MAX_CONSIDERACOES = 1500
_DEFESA = re.compile(r"Em sua defesa[^\n]*\n(.*?)\n\s*FUNDAMENTA[ÇC][ÃA]O", re.S | re.I)
_MERITO = re.compile(r"Quanto ao m[ée]rito(.*?)DISPOSITIVO", re.S | re.I)
_DISPOSITIVO = re.compile(r"DISPOSITIVO DA DECIS[ÃA]O\s*(.*?)(?:Belo Horizonte,|$)", re.S | re.I)
_SEM_MERITO = re.compile(r"^\W*(,\s*)?deixo de (analisar|apreciar|adentrar)", re.I)
# Cabeçalho e rodapé repetidos em cada página do voto.
_CABECALHO = re.compile(
    r"(P[áa]gina \d+ de \d+|\d+/\d+\s*$|JUNTA INTEGRADA DE JULGAMENTO FISCAL[^\n]*|PREFEITURA DE BELO HORIZONTE"
    r"|Poder Executivo|JIJFI[^\n]*|\d+ª SESS[ÃA]O[^\n]*|Sess[ãa]o \d+ª[^\n]*)",
    re.M | re.I,
)

_CANCELOU = re.compile(
    r"restando cancelad|(?<!in)defiro\W+(?:\w+\W+){0,4}cancelamento|cancelo\b|cancelad[oa]s? de of[ií]cio"
    r"|julgo (?:nulo|insubsistente)",
    re.I,
)
_NAO_CANCELOU = re.compile(r"indefiro\W+(?:\w+\W+){0,4}cancelamento", re.I)
_PRORROGOU = re.compile(
    r"prorrogad[oa]|(?<!in)defiro\W+(?:\w+\W+){0,5}(?:prorroga|prazo|dilac)|conced\w+ (?:\w+ ){0,3}prazo"
    r"|novo prazo",
    re.I,
)


def chave_infracao(infracao: str) -> str:
    """A infração como chave de busca: sem acentos, caixa e pontuação ("ocupar habitar ou utilizar...")."""
    return " ".join(re.findall(r"[a-z0-9]+", normalizar(infracao)))


def pedido_do_assunto(assunto: str) -> Pedido | None:
    """Cancelamento, prazo ou os dois, pelo assunto do processo; None se for outra coisa."""
    texto = normalizar(assunto)
    if _DOBRADO.sub(r"\1", texto) != texto and not _PRAZO.search(texto) and not _CANCELAMENTO.search(texto):
        texto = _DOBRADO.sub(r"\1", texto)
    prazo = bool(_PRAZO.search(texto))
    cancelamento = bool(_CANCELAMENTO.search(texto))
    if prazo and cancelamento:
        return "ambos"
    if prazo:
        return "prazo"
    if cancelamento:
        return "cancelamento"
    return None


def _limpar(trecho: str) -> str:
    return re.sub(r"\s+", " ", _CABECALHO.sub(" ", trecho)).strip()


_EXTENSO = {
    "quinze": 15,
    "trinta": 30,
    "quarenta e cinco": 45,
    "sessenta": 60,
    "noventa": 90,
    "cento e vinte": 120,
    "cento e cinquenta": 150,
    "cento e oitenta": 180,
    "trezentos e sessenta": 360,
}
_DIAS = re.compile(
    r"(?:por|mais|de|em|prazo)\s+(?:mais\s+)?(\d{1,3}|" + "|".join(sorted(_EXTENSO, key=len, reverse=True)) + r")"
    r"\s*(?:\([^)]*\)\s*)?dias"
)
_PERIODO = re.compile(r"de (\d{2})/(\d{2})/(\d{4}) (?:a|até|ate) (?:o dia )?(\d{2})/(\d{2})/(\d{4})")


def dias_prorrogados(dispositivo: str) -> int | None:
    """Quantos dias de prorrogação o dispositivo concedeu ("por 90 dias", "cento e oitenta dias", período)."""
    texto = normalizar(dispositivo)
    achado = _DIAS.search(texto)
    if achado:
        valor = achado.group(1)
        return int(valor) if valor.isdigit() else _EXTENSO[valor]
    periodo = _PERIODO.search(texto)
    if periodo:
        d, m, a, d2, m2, a2 = (int(x) for x in periodo.groups())
        try:
            dias = (date(a2, m2, d2) - date(a, m, d)).days
        except ValueError:
            return None
        return dias if 0 < dias <= 400 else None
    return None


@dataclass(frozen=True, slots=True)
class Desfecho:
    """Cada pedido teve resultado próprio; None quando o pedido não foi feito."""

    cancelou: bool | None
    prorrogou: bool | None
    dias: int | None = None


def desfecho(pedido: Pedido, grupo_resultado: str, dispositivo: str) -> Desfecho | None:
    """O que foi decidido sobre cada pedido. None se a defesa não foi conhecida ou não dá para saber."""
    if grupo_resultado not in ("deferido", "indeferido"):
        return None
    pediu_cancelamento = pedido in ("cancelamento", "ambos")
    pediu_prazo = pedido in ("prazo", "ambos")
    if grupo_resultado == "indeferido":
        return Desfecho(False if pediu_cancelamento else None, False if pediu_prazo else None)
    if pedido == "cancelamento":
        return Desfecho(True, None)
    if pedido == "prazo":
        return Desfecho(None, True, dias_prorrogados(dispositivo))
    cancelou = bool(_CANCELOU.search(dispositivo)) and not _NAO_CANCELOU.search(dispositivo)
    prorrogou = bool(_PRORROGOU.search(dispositivo))
    if not cancelou and not prorrogou:
        return None
    return Desfecho(cancelou, prorrogou, dias_prorrogados(dispositivo) if prorrogou else None)


@dataclass(frozen=True, slots=True)
class Precedente:
    pedido: Pedido
    defesa: str
    merito: str
    tipos: list[str]
    desfecho: Desfecho
    consideracoes: str = ""


def precedente(texto: str, assunto: str, grupo_resultado: str) -> Precedente | None:
    """O voto como precedente de mérito, ou None se faltar pedido, defesa, análise ou desfecho."""
    pedido = pedido_do_assunto(assunto)
    defesa = _DEFESA.search(texto)
    merito = _MERITO.search(texto)
    dispositivo = _DISPOSITIVO.search(texto)
    if not (pedido and defesa and merito and dispositivo) or _SEM_MERITO.match(merito.group(1)):
        return None
    resultado = desfecho(pedido, grupo_resultado, _limpar(dispositivo.group(1)))
    if resultado is None:
        return None
    texto_defesa = _limpar(defesa.group(1))
    achadas = _CONSIDERACOES.search(texto)
    consideracoes = _limpar(achadas.group(1)).strip('“”" ') if achadas else ""
    return Precedente(
        pedido=pedido,
        defesa=texto_defesa,
        merito=_limpar(merito.group(1)).lstrip(",. "),
        tipos=classificar(texto_defesa),
        desfecho=resultado,
        consideracoes=consideracoes[:MAX_CONSIDERACOES],
    )
