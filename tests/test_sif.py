"""Busca de autos no SIF (/api/relator/sif/autos), com um SIF falso: nada sai para a rede."""

from __future__ import annotations

import base64
import json
import threading
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from api.relator import servico, sif
from api.relator.schemas import AutoLido, RelatorioLido, TrechoOcultar

ACAO = "https://acesso.pbh.gov.br/login-actions/authenticate?session_code=abc&amp;tab_id=1"
TELA = f"""<html><form id="kc-form-login" action="https://outro/"></form>
<form id="{sif.FORMULARIO}" class="x" action="{ACAO}" method="post"></form></html>"""
TELA_RECUSADA = '<html><span id="input-error">Usuário ou senha inválidos.</span></html>'


@dataclass
class Resp:
    status_code: int = 200
    text: str = ""
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def content(self) -> bytes:
        return self.text.encode()


def _pdf(conteudo: str) -> Resp:
    """Como o SIF devolve um PDF: base64 em {"data": {"base64": ...}}, às vezes com lixo antes do %PDF."""
    dados = base64.b64encode(b"\xef\xbb\xbf%PDF-" + conteudo.encode()).decode()
    return Resp(text=json.dumps({"data": {"base64": dados, "mime": "application/pdf"}}))


def _busca(*itens: dict[str, Any]) -> Resp:
    return Resp(text=json.dumps({"success": True, "data": {"data": list(itens)}}))


AUTO_NOVO = {
    "id": 534890,
    "codigo": "20260108588AT",
    "id_vistoria": 1516510,
    "id_demanda_legado": None,
    "data_ciencia": "2026-11-05T03:00:00.000000Z",
    "situacao_ciencia": {"descricao": "Publicado"},
    "vistoria": {
        "id": 1516510,
        "consideracao": "<p>Constatou-se a obra&nbsp;sem alvar&aacute;.</p><p>Lavrado o auto.</p>",
    },
}
AUTO_MIGRADO = {
    "id": 515758,
    "codigo": "20260015182AN",
    "id_vistoria": 1343041,
    "id_demanda_legado": 765902,
    "data_ciencia": "2026-05-21T03:00:00.000000Z",
    "situacao_ciencia": {"descricao": "Publicado"},
    "vistoria": {"id": 1343041, "consideracao": None},
}


class SifFalso:
    """Responde como a PBH e o SIF; `rotas` liga o começo da URL a uma resposta."""

    def __init__(self, rotas: dict[str, Resp], login_ok: bool = True, tela: Resp | None = None) -> None:
        self.rotas = rotas
        self.login_ok = login_ok
        self.tela = tela or Resp(text=TELA)
        self.pedidos: list[tuple[str, str, dict[str, Any]]] = []
        self._trava = threading.Lock()

    def get(self, url: str, **kwargs: Any) -> Resp:
        with self._trava:
            self.pedidos.append(("GET", url, kwargs))
        if url.startswith(sif.OIDC_URL + "/auth?"):
            self.estado = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["state"][0]
            return self.tela
        for inicio, resposta in self.rotas.items():
            if url.startswith(inicio):
                return resposta
        return Resp(404, '{"success": false}')

    def post(self, url: str, **kwargs: Any) -> Resp:
        with self._trava:
            self.pedidos.append(("POST", url, kwargs))
        if url == ACAO.replace("&amp;", "&"):
            if not self.login_ok:
                return Resp(200, TELA_RECUSADA)
            return Resp(302, "", {"location": f"{sif.RETORNO}?state={self.estado}&code=codigo"})
        if url == sif.OIDC_URL + "/token":
            return Resp(text=json.dumps({"access_token": "token-sif"}))
        return Resp(404)


def _ler_auto(pdf: bytes) -> AutoLido:
    """Leitor falso: o "PDF" é '%PDF-<número>|<formato>|<prazo de cumprimento>'."""
    numero, formato, cumprimento = pdf.decode().removeprefix("%PDF-").split("|")
    return AutoLido(
        reconhecido=True,
        formato="legado" if formato == "legado" else "novo",
        numero_auto=numero,
        infracao="Infração",
        dispositivo_legal_transgredido="Art. 1º",
        lei="LEI 1/00",
        local_constatacao="Rua A",
        data_lavratura=None,
        prazo_defesa_dias=45,
        prazo_cumprimento_dias=int(cumprimento) if cumprimento else None,
    )


def _ler_relatorio(pdf: bytes) -> RelatorioLido:
    """Leitor falso: o "PDF" é '%PDF-<considerações>|<fiscal>'."""
    consideracoes, fiscal = pdf.decode().removeprefix("%PDF-").split("|")
    return RelatorioLido(
        reconhecido=True,
        consideracoes_fiscais=consideracoes,
        fiscal=fiscal or None,
        autos_lavrados=[],
        trechos_sugeridos=[TrechoOcultar(trecho="Fulano", motivo="denunciante")],
    )


def _buscar(falso: SifFalso, *numeros: str) -> list[Any]:
    return sif.buscar_autos("usuario", "senha", list(numeros), _ler_auto, _ler_relatorio, criar=lambda: falso)


def _rotas_dos_dois() -> dict[str, Resp]:
    return {
        sif.BUSCA.format(numero="20260108588AT"): _busca(AUTO_NOVO),
        sif.BUSCA.format(numero="20260015182AN"): _busca(AUTO_MIGRADO),
        sif.PDF_NOVO.format(id=534890): _pdf("20260108588AT|novo|"),
        sif.PDF_NOVO.format(id=515758): _pdf("20260015182AN|novo|"),
        sif.PDF_LEGADO.format(numero="20260015182AN"): _pdf("20260015182AN|legado|90"),
        sif.VISTORIA_LEGADO.format(id=1343041): _pdf("Foi realizada diligência.|MARIA FICTICIA SOUZA"),
        # O relatório do SIF novo de um auto migrado não tem as considerações nem o fiscal.
        sif.VISTORIA_NOVO.format(id=1343041): _pdf("|"),
        sif.VISTORIA_NOVO.format(id=1516510): _pdf("Constatou-se a obra sem alvará.|JOAO FICTICIO LIMA"),
    }


def test_auto_do_sif_novo() -> None:
    falso = SifFalso(_rotas_dos_dois())
    [auto] = _buscar(falso, "20260108588AT")
    assert auto.encontrado
    assert auto.auto.formato == "novo"
    assert auto.consideracoes_fiscais == "Constatou-se a obra sem alvará.\nLavrado o auto."
    assert auto.data_ciencia == "2026-11-05"
    assert auto.forma_ciencia == "Publicado"
    # O fiscal vem do Relatório de Vistoria do SIF novo.
    assert auto.fiscal == "JOAO FICTICIO LIMA"
    # O token do login vai em cada consulta.
    consultas = [p for p in falso.pedidos if p[1].startswith(sif.SIF_URL)]
    assert all(p[2]["headers"]["Authorization"] == "Bearer token-sif" for p in consultas)


def test_auto_migrado_usa_o_pdf_do_legado_e_o_relatorio_de_vistoria() -> None:
    [auto] = _buscar(SifFalso(_rotas_dos_dois()), "20260015182AN")
    # O PDF original guarda o prazo para cumprimento que a reimpressão do SIF novo perde.
    assert auto.auto.formato == "legado"
    assert auto.auto.prazo_cumprimento_dias == 90
    assert auto.consideracoes_fiscais == "Foi realizada diligência."
    assert auto.fiscal == "MARIA FICTICIA SOUZA"
    assert [t.trecho for t in auto.trechos_sugeridos] == ["Fulano"]
    assert auto.data_ciencia == "2026-05-21"


def test_varios_autos_em_paralelo_com_um_login_so() -> None:
    falso = SifFalso(_rotas_dos_dois())
    autos = _buscar(falso, "20260108588AT", "20260015182AN", "20260108588AT")
    assert [a.numero for a in autos] == ["20260108588AT", "20260015182AN"]
    assert sum(1 for p in falso.pedidos if p[1] == sif.OIDC_URL + "/token") == 1


def test_pdf_de_outro_auto_e_descartado() -> None:
    rotas = _rotas_dos_dois()
    # O legado às vezes devolve o PDF de outro auto: vale o do SIF novo.
    rotas[sif.PDF_LEGADO.format(numero="20260015182AN")] = _pdf("20220006273AN|legado|30")
    [auto] = _buscar(SifFalso(rotas), "20260015182AN")
    assert auto.auto.numero_auto == "20260015182AN"
    assert auto.auto.formato == "novo"


def test_auto_fora_do_sif_novo_vem_do_legado() -> None:
    rotas = {
        sif.BUSCA.format(numero="20190000001AN"): _busca(),
        sif.PDF_LEGADO.format(numero="20190000001AN"): _pdf("20190000001AN|legado|30"),
    }
    [auto] = _buscar(SifFalso(rotas), "20190000001AN")
    assert auto.encontrado
    assert auto.auto.formato == "legado"
    assert auto.consideracoes_fiscais is None


def test_auto_inexistente() -> None:
    [auto] = _buscar(SifFalso({}), "20260000000AT")
    assert not auto.encontrado
    assert auto.erro == "auto não encontrado no SIF"


def test_falha_num_auto_nao_derruba_os_outros() -> None:
    rotas = _rotas_dos_dois()
    rotas[sif.BUSCA.format(numero="20260015182AN")] = Resp(500, "erro")
    novo, migrado = _buscar(SifFalso(rotas), "20260108588AT", "20260015182AN")
    assert novo.encontrado
    assert not migrado.encontrado
    assert "HTTP 500" in (migrado.erro or "")


def test_login_recusado() -> None:
    with pytest.raises(sif.LoginRecusado, match="Usuário ou senha inválidos"):
        _buscar(SifFalso({}, login_ok=False), "20260108588AT")


def test_tela_de_login_bloqueada() -> None:
    with pytest.raises(sif.ErroSif, match="HTTP 403"):
        _buscar(SifFalso({}, tela=Resp(403, "")), "20260108588AT")


def test_tela_de_login_mudou() -> None:
    with pytest.raises(sif.ErroSif, match="formulário"):
        _buscar(SifFalso({}, tela=Resp(200, "<form id='outro'></form>")), "20260108588AT")


@pytest.mark.parametrize(
    ("numero", "valido"),
    [
        ("20260108588AT", True),
        ("20260015182AN", True),
        ("2026010858AT", False),
        ("202601085880AT", False),
        ("20260108588A1", False),
        ("2026O108588AT", False),
    ],
)
def test_numero_do_auto(numero: str, valido: bool) -> None:
    assert sif.numero_valido(numero) is valido


@pytest.mark.parametrize(
    ("valor", "esperado"),
    [
        ("2026-11-05T03:00:00.000000Z", "2026-11-05"),
        ("2026-11-05T02:59:00Z", "2026-11-04"),
        ("", None),
        (None, None),
        ("ontem", None),
    ],
)
def test_data_da_ciencia_em_brasilia(valor: Any, esperado: str | None) -> None:
    assert sif.data_da_ciencia(valor) == esperado


def test_texto_do_html() -> None:
    assert sif.texto_do_html("<p>Um&nbsp; dois</p><p><br></p><p>Três<br/>quatro</p>") == "Um dois\nTrês\nquatro"


# ---------- Rota ----------


@pytest.fixture
def cliente() -> TestClient:
    return TestClient(create_app(relator=True))


@pytest.fixture
def usar_sif(monkeypatch: pytest.MonkeyPatch) -> Callable[[SifFalso], None]:
    def usar(falso: SifFalso) -> None:
        original = sif.buscar_autos

        def buscar(*args: Any, **kwargs: Any) -> Any:
            return original(*args, criar=lambda: falso, **kwargs)

        monkeypatch.setattr(sif, "buscar_autos", buscar)
        monkeypatch.setattr(servico, "ler_auto_pdf", _ler_auto)
        monkeypatch.setattr(servico, "ler_relatorio_pdf", _ler_relatorio)

    return usar


PEDIDO = {"usuario": "servidor", "senha": "segredo", "autos": ["20260108588at", "20260015182AN"]}


def test_rota_busca_os_autos(cliente: TestClient, usar_sif: Callable[[SifFalso], None]) -> None:
    falso = SifFalso(_rotas_dos_dois())
    usar_sif(falso)
    resposta = cliente.post("/api/relator/sif/autos", json=PEDIDO)
    assert resposta.status_code == 200
    autos = resposta.json()["autos"]
    assert [a["numero"] for a in autos] == ["20260108588AT", "20260015182AN"]
    assert autos[1]["auto"]["prazo_cumprimento_dias"] == 90
    login = next(p for p in falso.pedidos if p[0] == "POST" and "authenticate" in p[1])
    assert login[2]["data"] == {"username": "servidor", "password": "segredo"}
    # A senha não volta na resposta.
    assert "segredo" not in resposta.text


def test_rota_recusa_numero_com_tamanho_errado(cliente: TestClient, usar_sif: Callable[[SifFalso], None]) -> None:
    falso = SifFalso(_rotas_dos_dois())
    usar_sif(falso)
    resposta = cliente.post("/api/relator/sif/autos", json={**PEDIDO, "autos": ["2026010858AT"]})
    assert resposta.status_code == 422
    assert "13 caracteres" in resposta.json()["erro"]["mensagem"]
    # Nem tenta o login.
    assert falso.pedidos == []


def test_rota_login_recusado(cliente: TestClient, usar_sif: Callable[[SifFalso], None]) -> None:
    usar_sif(SifFalso({}, login_ok=False))
    resposta = cliente.post("/api/relator/sif/autos", json=PEDIDO)
    assert resposta.status_code == 401
    assert resposta.json()["erro"]["codigo"] == "nao_autorizado"
    assert "segredo" not in resposta.text


def test_rota_sif_fora_do_ar(cliente: TestClient, usar_sif: Callable[[SifFalso], None]) -> None:
    usar_sif(SifFalso({}, tela=Resp(503, "")))
    resposta = cliente.post("/api/relator/sif/autos", json=PEDIDO)
    assert resposta.status_code == 502
    assert resposta.json()["erro"]["codigo"] == "fonte_indisponivel"


def test_rota_erro_inesperado(
    cliente: TestClient, usar_sif: Callable[[SifFalso], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    def quebra(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("conexão perdida com usuario=servidor")

    monkeypatch.setattr(sif, "buscar_autos", quebra)
    resposta = cliente.post("/api/relator/sif/autos", json=PEDIDO)
    assert resposta.status_code == 502
    assert "servidor" not in resposta.text


def test_rota_valida_o_pedido(cliente: TestClient) -> None:
    resposta = cliente.post("/api/relator/sif/autos", json={**PEDIDO, "autos": []})
    assert resposta.status_code == 422
    resposta = cliente.post("/api/relator/sif/autos", json={**PEDIDO, "senha": ""})
    assert resposta.status_code == 422
    assert "segredo" not in resposta.text


def test_sem_relatorio_de_vistoria_o_fiscal_fica_vazio() -> None:
    rotas = _rotas_dos_dois()
    del rotas[sif.VISTORIA_NOVO.format(id=1516510)]
    [auto] = _buscar(SifFalso(rotas), "20260108588AT")
    assert auto.encontrado
    assert auto.fiscal is None
    # As considerações do cadastro da vistoria continuam.
    assert auto.consideracoes_fiscais == "Constatou-se a obra sem alvará.\nLavrado o auto."


def test_relatorio_do_legado_sem_fiscal_tenta_o_do_sif_novo() -> None:
    rotas = _rotas_dos_dois()
    rotas[sif.VISTORIA_LEGADO.format(id=1343041)] = _pdf("|")
    rotas[sif.VISTORIA_NOVO.format(id=1343041)] = _pdf("Considerações do SIF novo.|PEDRO FICTICIO")
    [auto] = _buscar(SifFalso(rotas), "20260015182AN")
    assert auto.fiscal == "PEDRO FICTICIO"
    assert auto.consideracoes_fiscais == "Considerações do SIF novo."
