"""Busca dos autos e das considerações fiscais no SIF, com o login do servidor que usa o site.

O usuário e a senha chegam na requisição, servem só ao login daquela busca e são descartados: nada é
gravado, e o log registra só rota, status e duração. A PBH recusa (HTTP 403) quem não parece
navegador; o curl_cffi imita o Chrome na conexão, sem abrir um navegador.

Para cada auto: a busca pelo número no SIF novo (sem filtro de status, com os cancelados) dá o id
interno, a data da ciência e a vistoria. O PDF do auto é o original: o do legado, se o auto veio de
lá, ou o relatório do SIF novo. As considerações fiscais vêm da vistoria no SIF novo ou, nos autos
migrados, do Relatório de Vistoria do legado.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import secrets
import urllib.parse
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, Protocol, cast

from autos_pbh import PdfInvalido

from api.relator.schemas import AutoDoSif, AutoLido, RelatorioLido

SIF_URL = "https://sif.pbh.gov.br"
OIDC_URL = "https://acesso.pbh.gov.br/auth/realms/PBH/protocol/openid-connect"
CLIENTE = "SIF"
RETORNO = SIF_URL + "/"
FORMULARIO = "kc-form-servidor-login"
BUSCA = SIF_URL + "/api/vistorias-auto?page=1&limit=10&vistorias_auto*codigo={numero}"
PDF_NOVO = SIF_URL + "/api/vistorias-auto/{id}/relatorio"
PDF_LEGADO = SIF_URL + "/api/vistorias-auto/{numero}/relatorio-legado"
VISTORIA_LEGADO = SIF_URL + "/api/vistorias/{id}/relatorio-legado"
VISTORIA_NOVO = SIF_URL + "/api/vistorias/{id}/relatorio-pdf"

# Ano (4), sequência (7) e tipo (2 letras): 20260108588AT.
NUMERO_AUTO = re.compile(r"^\d{11}[A-Z]{2}$")
MAX_AUTOS = 10
# Teste de carga do extrator: até 8 consultas ao mesmo tempo sem o SIF ficar mais lento.
CONCORRENCIA = 8
TEMPO = 12.0  # segundos por chamada; o API Gateway corta a requisição em 30 s
# A data da ciência vem em UTC (meia-noite de Brasília = 03:00Z); o Brasil não tem horário de verão.
BRASILIA = timezone(timedelta(hours=-3))


class ErroSif(Exception):
    """O SIF não respondeu como esperado."""


class LoginRecusado(ErroSif):
    """Usuário ou senha não aceitos pela PBH."""


class Resposta(Protocol):
    status_code: int
    text: str
    content: bytes

    @property
    def headers(self) -> Any: ...


class Http(Protocol):
    def get(self, url: str, **kwargs: Any) -> Resposta: ...

    def post(self, url: str, **kwargs: Any) -> Resposta: ...


def criar_http() -> Http:
    from curl_cffi import requests

    sessao: Any = requests.Session(impersonate="chrome", timeout=TEMPO)
    return cast(Http, sessao)


def numero_valido(numero: str) -> bool:
    return bool(NUMERO_AUTO.fullmatch(numero))


_MENSAGEM = re.compile(
    r'(?s)<[^>]+(?:id="input-error"|class="[^"]*(?:kc-feedback-text|alert-error)[^"]*")[^>]*>(.*?)</', re.I
)


def _acao_do_formulario(pagina: str) -> str | None:
    """O endereço para onde o formulário de servidor envia usuário e senha."""
    for tag in re.findall(r"<form\b[^>]*>", pagina, re.IGNORECASE):
        if f'id="{FORMULARIO}"' in tag and (acao := re.search(r'action="([^"]+)"', tag)):
            return html.unescape(acao.group(1))
    return None


def _mensagem_de_erro(pagina: str) -> str:
    achado = _MENSAGEM.search(pagina)
    texto = re.sub(r"<[^>]+>|\s+", " ", html.unescape(achado.group(1))).strip() if achado else ""
    return texto or "usuário ou senha não aceitos"


def entrar(http: Http, usuario: str, senha: str) -> str:
    """Login de servidor pela tela da PBH (OpenID Connect com PKCE); devolve o token do SIF."""
    verificador = secrets.token_urlsafe(48)
    desafio = base64.urlsafe_b64encode(hashlib.sha256(verificador.encode()).digest()).rstrip(b"=").decode()
    estado = secrets.token_urlsafe(16)
    parametros = {
        "client_id": CLIENTE,
        "redirect_uri": RETORNO,
        "response_type": "code",
        "response_mode": "query",
        "scope": "openid",
        "state": estado,
        "nonce": secrets.token_urlsafe(16),
        "code_challenge": desafio,
        "code_challenge_method": "S256",
    }
    tela = http.get(OIDC_URL + "/auth?" + urllib.parse.urlencode(parametros))
    if tela.status_code != 200:
        raise ErroSif(f"A tela de login da PBH recusou o acesso (HTTP {tela.status_code}).")
    acao = _acao_do_formulario(tela.text)
    if not acao:
        raise ErroSif("A tela de login da PBH mudou: o formulário de servidor não foi encontrado.")
    enviado = http.post(acao, data={"username": usuario, "password": senha}, allow_redirects=False)
    destino = enviado.headers.get("location") or ""
    devolvido = urllib.parse.parse_qs(urllib.parse.urlsplit(destino).query)
    if enviado.status_code not in (302, 303) or devolvido.get("state") != [estado] or not devolvido.get("code"):
        raise LoginRecusado(f"Login no SIF recusado: {_mensagem_de_erro(enviado.text)}.")
    token = http.post(
        OIDC_URL + "/token",
        data={
            "grant_type": "authorization_code",
            "client_id": CLIENTE,
            "code": devolvido["code"][0],
            "redirect_uri": RETORNO,
            "code_verifier": verificador,
        },
    )
    try:
        acesso = json.loads(token.text).get("access_token")
    except (ValueError, AttributeError):
        acesso = None
    if token.status_code != 200 or not isinstance(acesso, str) or not acesso:
        raise ErroSif("A PBH não entregou o token do SIF.")
    return acesso


def _json(resposta: Resposta) -> Any:
    try:
        return json.loads(resposta.text)
    except ValueError:
        return None


def _pdf(resposta: Resposta) -> bytes | None:
    """O PDF que vem em {"data": {"base64": ...}}, ou None."""
    if resposta.status_code != 200:
        return None
    corpo = _json(resposta)
    dados = corpo.get("data") if isinstance(corpo, dict) else None
    conteudo = dados.get("base64") if isinstance(dados, dict) else None
    if not isinstance(conteudo, str) or not conteudo.strip():
        return None
    pdf = base64.b64decode(conteudo)
    inicio = pdf.find(b"%PDF")
    return pdf[inicio:] if inicio != -1 else None


def texto_do_html(trecho: str) -> str:
    """As considerações do SIF novo vêm em HTML (<p>...</p>): texto com um parágrafo por linha."""
    texto = re.sub(r"(?i)<br\s*/?>|</p\s*>|</div\s*>|</li\s*>", "\n", trecho)
    texto = html.unescape(re.sub(r"<[^>]+>", "", texto)).replace("\xa0", " ")
    linhas = (" ".join(linha.split()) for linha in texto.splitlines())
    return "\n".join(linha for linha in linhas if linha)


def data_da_ciencia(valor: Any) -> str | None:
    """'2026-11-05T03:00:00.000000Z' → '2026-11-05' (data de Brasília)."""
    if not isinstance(valor, str) or not valor:
        return None
    try:
        instante = datetime.fromisoformat(valor.replace("Z", "+00:00"))
    except ValueError:
        return None
    if instante.tzinfo is None:
        instante = instante.replace(tzinfo=UTC)
    return instante.astimezone(BRASILIA).date().isoformat()


class Consulta:
    """Uma busca: o token do login e os leitores de PDF (os mesmos das rotas /auto e /relatorio-vistoria)."""

    def __init__(
        self,
        token: str,
        criar: Callable[[], Http],
        ler_auto: Callable[[bytes], AutoLido],
        ler_relatorio: Callable[[bytes], RelatorioLido],
    ) -> None:
        self._cabecalho = {"Authorization": "Bearer " + token, "Accept": "application/json"}
        self._criar = criar
        self._ler_auto = ler_auto
        self._ler_relatorio = ler_relatorio

    def _get(self, http: Http, url: str) -> Resposta:
        return http.get(url, headers=self._cabecalho)

    def auto(self, numero: str) -> AutoDoSif:
        try:
            return self._auto(self._criar(), numero)
        except Exception as exc:  # um auto com problema não derruba os outros
            mensagem = str(exc) if isinstance(exc, ErroSif) else "o SIF não respondeu; tente de novo"
            return AutoDoSif(numero=numero, encontrado=False, erro=mensagem)

    def _auto(self, http: Http, numero: str) -> AutoDoSif:
        busca = self._get(http, BUSCA.format(numero=numero))
        if busca.status_code not in (200, 404):
            raise ErroSif(f"a busca no SIF falhou (HTTP {busca.status_code})")
        corpo = _json(busca) if busca.status_code == 200 else None
        lista = corpo.get("data", {}).get("data", []) if isinstance(corpo, dict) else []
        item = next((i for i in lista if isinstance(i, dict) and i.get("codigo") == numero), None)

        legado = PDF_LEGADO.format(numero=numero)
        if item is None:
            # Fora do SIF novo: só o PDF do legado, sem a vistoria.
            lido = self._ler_pdf_do_auto(http, numero, [legado])
            if lido is None:
                return AutoDoSif(numero=numero, encontrado=False, erro="auto não encontrado no SIF")
            return AutoDoSif(numero=numero, encontrado=True, auto=lido)

        novo = PDF_NOVO.format(id=item.get("id"))
        migrado = item.get("id_demanda_legado") is not None
        # O PDF original: o do legado guarda campos (o prazo para cumprimento) que a reimpressão do SIF novo perde.
        urls = [legado, novo] if migrado else [novo, legado]
        lido = self._ler_pdf_do_auto(http, numero, urls)
        vistoria = item.get("vistoria")
        vistoria = vistoria if isinstance(vistoria, dict) else {}
        relatorio = self._relatorio_de_vistoria(http, item.get("id_vistoria"), migrado)
        # As considerações do SIF novo vêm limpas no cadastro da vistoria; nos autos migrados, só no relatório.
        consideracoes = texto_do_html(vistoria.get("consideracao") or "")
        if not consideracoes and relatorio is not None:
            consideracoes = relatorio.consideracoes_fiscais
        situacao = item.get("situacao_ciencia")
        forma = situacao.get("descricao") if isinstance(situacao, dict) else None
        return AutoDoSif(
            numero=numero,
            encontrado=True,
            auto=lido,
            consideracoes_fiscais=consideracoes or None,
            trechos_sugeridos=relatorio.trechos_sugeridos if relatorio is not None else [],
            fiscal=relatorio.fiscal if relatorio is not None else None,
            data_ciencia=data_da_ciencia(item.get("data_ciencia")),
            forma_ciencia=forma if isinstance(forma, str) and forma else None,
        )

    def _relatorio_de_vistoria(self, http: Http, id_vistoria: Any, migrado: bool) -> RelatorioLido | None:
        """O Relatório de Vistoria: o do legado para autos migrados, o do SIF novo para os demais.
        Se o primeiro não trouxer o fiscal nem as considerações, tenta o outro."""
        if not id_vistoria:
            return None
        urls = [VISTORIA_LEGADO, VISTORIA_NOVO] if migrado else [VISTORIA_NOVO, VISTORIA_LEGADO]
        achado: RelatorioLido | None = None
        for url in urls:
            pdf = _pdf(self._get(http, url.format(id=id_vistoria)))
            if pdf is None:
                continue
            try:
                lido = self._ler_relatorio(pdf)
            except PdfInvalido:
                continue
            if lido.reconhecido:
                achado = achado or lido
                if lido.fiscal or lido.consideracoes_fiscais:
                    return lido
        return achado

    def _ler_pdf_do_auto(self, http: Http, numero: str, urls: list[str]) -> AutoLido | None:
        """O primeiro PDF que é o auto pedido. O legado às vezes devolve o PDF de outro auto."""
        reserva: AutoLido | None = None
        for url in urls:
            pdf = _pdf(self._get(http, url))
            if pdf is None:
                continue
            try:
                lido = self._ler_auto(pdf)
            except PdfInvalido:
                continue
            if lido.reconhecido and lido.numero_auto == numero:
                return lido
            reserva = reserva or (lido if lido.reconhecido and not lido.numero_auto else None)
        return reserva


def buscar_autos(
    usuario: str,
    senha: str,
    numeros: list[str],
    ler_auto: Callable[[bytes], AutoLido],
    ler_relatorio: Callable[[bytes], RelatorioLido],
    criar: Callable[[], Http] = criar_http,
) -> list[AutoDoSif]:
    """Um login e a busca de cada auto em paralelo, na ordem pedida."""
    token = entrar(criar(), usuario, senha)
    consulta = Consulta(token, criar, ler_auto, ler_relatorio)
    unicos = list(dict.fromkeys(numeros))
    with ThreadPoolExecutor(max_workers=min(CONCORRENCIA, len(unicos))) as executor:
        return list(executor.map(consulta.auto, unicos))
