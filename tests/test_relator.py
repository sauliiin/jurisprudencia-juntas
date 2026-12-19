"""Rotas /api/relator/*: PDFs em memória, máscara antes do modelo, saída validada e CORS restrito."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from api.config import Settings
from api.main import create_app
from api.relator import servico
from api.services import llm
from api.services.llm import ModeloIndisponivel

PAGES = "https://sauliiin.github.io"


def _pdf(textos: list[tuple[float, float, str]]) -> bytes:
    """PDF mínimo (A4, Helvetica 7) com cada texto na posição (x, topo). Dados fictícios."""

    def escapa(texto: str) -> str:
        return texto.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    comandos = " ".join(f"1 0 0 1 {x} {842 - topo - 7} Tm ({escapa(t)}) Tj" for x, topo, t in textos)
    conteudo = f"BT /F1 7 Tf {comandos} ET".encode("cp1252")
    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 5 0 R >> >> "
        b"/Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(conteudo) + conteudo + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    pdf = b"%PDF-1.4\n"
    posicoes = []
    for numero, objeto in enumerate(objetos, start=1):
        posicoes.append(len(pdf))
        pdf += b"%d 0 obj\n" % numero + objeto + b"\nendobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1)
    pdf += b"".join(b"%010d 00000 n \n" % posicao for posicao in posicoes)
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objetos) + 1, xref)
    return pdf


AUTO = _pdf(
    [
        (259, 33, "AUTO DE INFRAÇÃO 20260000001AI"),
        (32, 76, "NOME/RAZÃO SOCIAL:"),
        (309, 76, "CPF/CNPJ:"),
        (32, 86, "PADARIA BOA VISTA LTDA"),
        (32, 119, "DATA DA CONSTATAÇÃO:"),
        (309, 119, "DOCUMENTO DE ORIGEM:"),
        (32, 129, "10/09/2026 13:59"),
        (32, 145, "LOCAL DA CONSTATAÇÃO:"),
        (32, 155, "RUA DAS FLORES, 10"),
        (32, 189, "DESCRIÇÃO DA INFRAÇÃO:"),
        (309, 189, "DETALHAMENTO RELACIONADO:"),
        (32, 199, "Deixar de roçar o lote."),
        (32, 248, "DISPOSITIVO LEGAL TRANSGREDIDO:"),
        (309, 248, "PRAZO PARA DEFESA CONTRA ESTE DOCUMENTO:"),
        (32, 258, "Lei 10534/12 - Art. 21"),
        (309, 258, "15 dias"),
        (32, 280, "04 - PENALIDADE IMPOSTA"),
    ]
)

RELATORIO = _pdf(
    [
        (242, 41, "RELATÓRIO DE VISTORIA 01/10/2026 1/1"),
        (44, 108, "- Ficha de Vistoria 1000000 Placa do Veículo (AN ou AI):"),
        (44, 140, "Contato:"),
        (310, 140, "CPF:"),
        (44, 150, "Carlos Antunes"),
        (310, 150, "00000000000"),
        (44, 400, "Documentos Fiscais lavrados"),
        (44, 412, "20260000001AI Deixar de roçar o lote."),
        (44, 600, "Considerações Fiscais"),
        (44, 615, "A fiscal Joana Pereira Lima atendeu a denúncia de Carlos Antunes, vizinho do lote."),
        (48, 779, "BM - NOME DO FISCAL:"),
        (48, 787, "012345-6 - JOANA PEREIRA LIMA"),
    ]
)


@pytest.fixture
def config(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "cors_origins": [PAGES],
            "llm_api_key": SecretStr("chave-de-teste"),
            "llm_api_key_ssm": None,
            "relator_pdf_max_bytes": 100_000,
        }
    )


@pytest.fixture
def cliente(config: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(config, relator=True)) as c:
        yield c


class Modelo:
    """Endpoint falso do modelo: responde em ordem e guarda os pedidos."""

    def __init__(self, *respostas: dict[str, Any] | str | ModeloIndisponivel) -> None:
        self.respostas = list(respostas)
        self.pedidos: list[dict[str, Any]] = []

    def __call__(self, _settings: Settings, _chave: str, pedido: dict[str, Any], timeout: float) -> dict[str, Any]:
        self.pedidos.append(pedido)
        resposta = self.respostas.pop(0)
        if isinstance(resposta, ModeloIndisponivel):
            raise resposta
        conteudo = resposta if isinstance(resposta, str) else json.dumps(resposta, ensure_ascii=False)
        return {"choices": [{"message": {"content": conteudo}}]}


@pytest.fixture
def modelo(monkeypatch: pytest.MonkeyPatch) -> Modelo:
    falso = Modelo()
    monkeypatch.setattr(llm, "postar_chat", falso)
    return falso


# ---------- Máscara ----------


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("CPF 123.456.789-09 e 12345678909", "CPF [CPF] e [CPF]"),
        ("CNPJ 12.345.678/0001-90", "CNPJ [CNPJ]"),
        ("fale com joao.silva@exemplo.com.br", "fale com [E-MAIL]"),
        ("tel (31) 99999-8888, 31 3333-4444 ou 3333 4444", "tel [TELEFONE], [TELEFONE] ou [TELEFONE]"),
        # números que não são dado pessoal ficam
        ("processo 31.00162774/2022-30, auto 20260000001AI", "processo 31.00162774/2022-30, auto 20260000001AI"),
        ("CEP 31530-330, em 10/09/2026, R$ 1.449,95", "CEP 31530-330, em 10/09/2026, R$ 1.449,95"),
        ("índice 824006 001 001-X", "índice 824006 001 001-X"),
    ],
)
def test_mascara(texto: str, esperado: str) -> None:
    assert servico.mascarar(texto) == esperado


# ---------- PDFs ----------


def test_auto_lido_do_pdf(cliente: TestClient) -> None:
    r = cliente.post("/api/relator/auto", content=AUTO, headers={"Content-Type": "application/pdf"})

    assert r.status_code == 200
    assert r.json() == {
        "reconhecido": True,
        "formato": "novo",
        "numero_auto": "20260000001AI",
        "infracao": "DEIXAR DE ROÇAR O LOTE.",
        "dispositivo_legal_transgredido": "LEI 10534/12 - ART. 21",
        "lei": "LEI 10534/12",
        "local_constatacao": "RUA DAS FLORES, 10",
        "data_lavratura": "2026-09-10",
        "prazo_defesa_dias": 15,
        # auto de infração: sem prazo para cumprimento
        "prazo_cumprimento_dias": None,
    }
    # o autuado não volta: o voto não precisa dele
    assert "PADARIA" not in r.text


def test_pdf_que_nao_e_auto_volta_vazio(cliente: TestClient) -> None:
    r = cliente.post(
        "/api/relator/auto", content=_pdf([(50, 50, "ATA DA SESSÃO")]), headers={"Content-Type": "application/pdf"}
    )

    assert r.status_code == 200
    assert r.json()["reconhecido"] is False
    assert r.json()["numero_auto"] == ""


@pytest.mark.parametrize(
    ("corpo", "tipo", "status", "codigo"),
    [
        (AUTO, "application/json", 415, "tipo_nao_suportado"),
        (b"%PDF" + b"0" * 100_000, "application/pdf", 413, "arquivo_grande_demais"),
        (b"nao e pdf", "application/pdf", 422, "parametros_invalidos"),
    ],
)
def test_pdf_recusado(cliente: TestClient, corpo: bytes, tipo: str, status: int, codigo: str) -> None:
    r = cliente.post("/api/relator/auto", content=corpo, headers={"Content-Type": tipo})

    assert r.status_code == status
    assert r.json()["erro"]["codigo"] == codigo


def test_relatorio_com_fiscal_e_contato_sugerido(cliente: TestClient) -> None:
    r = cliente.post("/api/relator/relatorio-vistoria", content=RELATORIO, headers={"Content-Type": "application/pdf"})

    corpo = r.json()
    assert r.status_code == 200
    # o fiscal entra no voto: o nome volta à parte, sem a matrícula, e fica nas considerações
    assert corpo["fiscal"] == "JOANA PEREIRA LIMA"
    assert corpo["consideracoes_fiscais"] == (
        "A fiscal Joana Pereira Lima atendeu a denúncia de Carlos Antunes, vizinho do lote."
    )
    assert corpo["autos_lavrados"] == ["20260000001AI"]
    # o contato não some em silêncio: vira sugestão para o relator
    assert corpo["trechos_sugeridos"] == [{"trecho": "Carlos Antunes", "motivo": "denunciante"}]


# ---------- Anonimizar ----------


def test_anonimizar_mascara_antes_e_so_devolve_trechos_existentes(cliente: TestClient, modelo: Modelo) -> None:
    modelo.respostas = [
        {
            "ocultar": [
                {"trecho": "Carlos Antunes", "motivo": "denunciante"},
                {"trecho": "Carlos Antunes", "motivo": "denunciante"},
                {"trecho": "Fulano que não está no texto", "motivo": "denunciante"},
                {"trecho": "o lote", "motivo": "autuado"},
                {"trecho": "fiscal Ana", "motivo": "fiscal"},
            ]
        }
    ]
    texto = "Denúncia de Carlos Antunes (CPF 123.456.789-09, tel 99999-8888); vistoria da fiscal Ana no lote."

    r = cliente.post("/api/relator/anonimizar", json={"texto": texto})

    assert r.status_code == 200
    assert r.json() == {
        "texto": "Denúncia de Carlos Antunes (CPF [CPF], tel [TELEFONE]); vistoria da fiscal Ana no lote.",
        "ocultar": [
            {"trecho": "Carlos Antunes", "motivo": "denunciante"},
            {"trecho": "fiscal Ana", "motivo": "fiscal"},
        ],
    }
    enviado = modelo.pedidos[0]["messages"][1]["content"]
    assert "123.456.789-09" not in enviado
    assert "99999-8888" not in enviado
    assert enviado.startswith("<texto>")


# ---------- Resumo ----------


def test_resumo_agrupa_a_materia_pessoal_no_fim(cliente: TestClient, modelo: Modelo) -> None:
    modelo.respostas = [
        "<think>vou listar</think>```json\n"
        + json.dumps(
            {
                "argumentos": [
                    {"texto": "Que a mãe está doente", "tipo": "pessoal"},
                    {"texto": "Que já limpou o lote", "tipo": "merito"},
                    {"texto": "Que já limpou o lote", "tipo": "merito"},
                    {"texto": "Que paga o IPTU em dia", "tipo": "pessoal"},
                    {"texto": "Requer o cancelamento do auto", "tipo": "pedido"},
                ],
                "observacao": " ",
            },
            ensure_ascii=False,
        )
        + "\n```"
    ]

    r = cliente.post(
        "/api/relator/resumo", json={"defesa": "Já limpei o lote, minha mãe está doente...", "consideracoes": "x"}
    )

    assert r.status_code == 200
    assert r.json() == {
        "argumentos": [
            {"texto": "Que já limpou o lote", "tipo": "merito"},
            {"texto": "Requer o cancelamento do auto", "tipo": "pedido"},
            {"texto": servico.PESSOAL, "tipo": "pessoal"},
        ],
        "observacao": None,
    }
    pedido = modelo.pedidos[0]
    assert pedido["temperature"] == 0
    assert pedido["response_format"] == {"type": "json_object"}
    assert "<consideracoes>" in pedido["messages"][1]["content"]


def test_defesa_curta_nao_chama_o_modelo(cliente: TestClient, modelo: Modelo) -> None:
    r = cliente.post("/api/relator/resumo", json={"defesa": "   ok   "})

    assert r.status_code == 200
    assert r.json()["argumentos"] == []
    assert r.json()["observacao"]
    assert modelo.pedidos == []


def test_limite_de_uso_passa_para_o_modelo_reserva(cliente: TestClient, modelo: Modelo, config: Settings) -> None:
    modelo.respostas = [
        ModeloIndisponivel("HTTP 429", status=429),
        {"argumentos": [{"texto": "Que o auto tem a data errada", "tipo": "formal"}], "observacao": None},
    ]

    r = cliente.post("/api/relator/resumo", json={"defesa": "O auto traz a data da vistoria errada."})

    assert r.status_code == 200
    assert [p["model"] for p in modelo.pedidos] == [config.llm_modelo, config.agente_modelo_reserva]


@pytest.mark.parametrize(
    "respostas",
    [
        ["sem json nenhum"],
        [{"argumentos": [{"texto": "Que x", "tipo": "inventado"}]}],
        [ModeloIndisponivel("HTTP 401", status=401)],
    ],
)
def test_resposta_ruim_do_modelo_vira_503(cliente: TestClient, modelo: Modelo, respostas: list[Any]) -> None:
    modelo.respostas = list(respostas)

    r = cliente.post("/api/relator/resumo", json={"defesa": "Texto da defesa com mais de vinte caracteres."})

    assert r.status_code == 503
    assert r.json()["erro"]["codigo"] == "indisponivel"


def test_sem_chave_vira_503(config: Settings) -> None:
    sem_chave = config.model_copy(update={"llm_api_key": None, "llm_api_key_ssm": None})
    with TestClient(create_app(sem_chave, relator=True)) as c:
        r = c.post("/api/relator/anonimizar", json={"texto": "Considerações do fiscal."})

    assert r.status_code == 503


def test_texto_acima_do_limite_e_recusado(cliente: TestClient) -> None:
    r = cliente.post("/api/relator/resumo", json={"defesa": "a" * 20_001})

    assert r.status_code == 422


# ---------- CORS e separação das duas aplicações ----------


@pytest.mark.parametrize(("origem", "liberada"), [(PAGES, True), ("https://outro.site", False)])
def test_cors_so_para_o_github_pages(cliente: TestClient, origem: str, liberada: bool) -> None:
    r = cliente.options("/api/relator/auto", headers={"Origin": origem, "Access-Control-Request-Method": "POST"})

    assert (r.headers.get("access-control-allow-origin") == origem) is liberada


def test_api_do_acervo_nao_carrega_o_pacote_dos_autos() -> None:
    # O Lambda da busca não leva o pdfplumber: importar o autos_pbh lá derrubaria a API.
    codigo = "import sys, api.lambda_handler; sys.exit('autos_pbh' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", codigo], check=False).returncode == 0


def test_app_do_relator_nao_tem_as_rotas_do_acervo(config: Settings) -> None:
    rotas = set(create_app(config, relator=True).openapi()["paths"])

    assert {"/api/relator/auto", "/api/relator/resumo"} <= rotas
    assert "/api/search" not in rotas
