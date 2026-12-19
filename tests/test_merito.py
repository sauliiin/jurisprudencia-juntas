"""Mérito a partir dos precedentes: tipos de argumento, leitura do acervo, índice e rotas."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from api.config import Settings
from api.indice import gerar_indice
from api.main import create_app
from api.relator import merito
from api.relator.acervo_merito import chave_infracao, desfecho, dias_prorrogados, pedido_do_assunto, precedente
from api.relator.argumentos import classificar
from api.relator.schemas import PedidoFundamentos, PrecedenteCitado
from api.services import llm
from api.services.llm import ModeloIndisponivel

INFRACAO = "DEIXAR DE ROÇAR OU LIMPAR TERRENO NÃO EDIFICADO COM FRENTE PARA LOGRADOURO PÚBLICO"
OUTRA_INFRACAO = "DEIXAR DE CONSTRUIR PASSEIO EM TERRENO COM FRENTE PARA LOGRADOURO PÚBLICO"


def _texto(defesa: str, analise: str, dispositivo: str, consideracoes: str = "") -> str:
    fatos = f"Considerações fiscais: {consideracoes}\n" if consideracoes else ""
    return (
        "JUNTA INTEGRADA DE JULGAMENTO FISCAL - II\nRELATÓRIO\nO Defendente recorre do seguinte auto.\n"
        f"{fatos}Em sua defesa, o recorrente alega o seguinte:\n{defesa}\nFUNDAMENTAÇÃO\n"
        f"A presente defesa é tempestiva.\nQuanto ao mérito, {analise}\nDISPOSITIVO DA DECISÃO\n{dispositivo}\n"
        "Belo Horizonte, 10 de março de 2025.\nRelator"
    )


def _voto(
    n: int,
    assunto: str,
    defesa: str,
    analise: str,
    dispositivo: str,
    infracao: str = INFRACAO,
    consideracoes: str = "",
) -> dict[str, Any]:
    return {
        "file_id": f"m{n}",
        "nome_arquivo": f"m{n}.pdf",
        "instancia": "1a_instancia",
        "decisao_instancia": "Decisão de 1ª instância",
        "protocolo": f"31.0000{n:03d}/2025-00",
        "assunto": assunto,
        "texto": _texto(defesa, analise, dispositivo, consideracoes),
        "autos": [{"numero": f"202500000{n:02d}AN", "infracao": infracao, "lei": "LEI 10534/12", "tipo": "AN"}],
        "drive_file_id_publico": f"drive{n}",
    }


MATO = "Constatado lote com mato alto e acúmulo de lixo na vistoria."
LIMPOU = "Que o lote já foi limpo, conforme fotos em anexo."
PRAZO = "Solicito a prorrogação do prazo por mais 90 dias para limpar o lote."
MANTIDO = "a regularização posterior não afasta a infração constatada pela fiscalização."
CANCELADO = "o interessado comprovou que o lote estava limpo na data da vistoria."
PRORROGADO = "cabe conceder o prazo pedido, dada a extensão do terreno."
NEGADO = "não há justificativa para dilatar o prazo já concedido."

VOTOS: list[tuple[dict[str, Any], str]] = [
    *[
        (
            _voto(
                i,
                "Cancelamento do auto",
                LIMPOU,
                MANTIDO,
                "Pelo exposto, CONHEÇO DA DEFESA e INDEFIRO o pedido.",
                consideracoes=MATO,
            ),
            "indeferido",
        )
        for i in range(1, 6)
    ],
    (
        _voto(
            6,
            "Cancelamento do auto",
            LIMPOU,
            CANCELADO,
            "Pelo exposto, CONHEÇO e DEFIRO o pedido, restando cancelado o auto.",
            consideracoes="Na vistoria o terreno estava roçado; constatado apenas entulho na calçada.",
        ),
        "deferido",
    ),
    *[
        (
            _voto(
                i,
                "Prorrogação de prazo do auto",
                PRAZO,
                PRORROGADO,
                "CONHEÇO e DEFIRO o pedido, prorrogando o prazo por 90 dias.",
            ),
            "deferido",
        )
        for i in range(7, 11)
    ],
    *[
        (_voto(i, "Prorrogação de prazo do auto", PRAZO, NEGADO, "CONHEÇO e INDEFIRO o pedido."), "indeferido")
        for i in range(11, 13)
    ],
    (
        _voto(
            13,
            "Cancelamento e prorrogação de prazo",
            f"{LIMPOU} {PRAZO}",
            PRORROGADO,
            "CONHEÇO DA DEFESA e INDEFIRO o pedido de cancelamento e DEFIRO o pedido de prorrogação, "
            "restando prorrogado por 60 dias o prazo.",
        ),
        "deferido",
    ),
    *[
        (
            _voto(
                i,
                "Cancelamento e prorrogação de prazo",
                f"{LIMPOU} {PRAZO}",
                PRORROGADO,
                "CONHEÇO DA DEFESA e INDEFIRO o pedido de cancelamento e DEFIRO o pedido de prorrogação, "
                "restando prorrogado por 90 dias o prazo.",
            ),
            "deferido",
        )
        for i in range(15, 19)
    ],
    # Outra infração da mesma lei: nunca entra na base de INFRACAO.
    (
        _voto(
            19,
            "Cancelamento do auto",
            LIMPOU,
            CANCELADO,
            "Pelo exposto, CONHEÇO e DEFIRO o pedido, restando cancelado o auto.",
            infracao=OUTRA_INFRACAO,
        ),
        "deferido",
    ),
    # A mesma infração, cortada no acervo: entra.
    (
        _voto(
            20,
            "Cancelamento do auto",
            LIMPOU,
            MANTIDO,
            "Pelo exposto, CONHEÇO DA DEFESA e INDEFIRO o pedido.",
            infracao=INFRACAO[:50],
        ),
        "indeferido",
    ),
    # Sem análise de mérito: não entra.
    (_voto(14, "Cancelamento do auto", LIMPOU, "deixo de analisar.", "NÃO CONHEÇO DA DEFESA."), "não conhecido"),
]

ENTENDIMENTO = {
    "arquivo": "vade.docx",
    "topicos": [
        {
            "titulo": "CAPÍTULO III – LIMPEZA URBANA › 1 - Lote",
            "texto": "A limpeza do lote depois da autuação não cancela o auto de notificação.",
        }
    ],
}


@pytest.fixture(scope="module")
def pasta(tmp_path_factory: pytest.TempPathFactory) -> Path:
    raiz = tmp_path_factory.mktemp("merito")
    gerar_indice([v for v, _ in VOTOS], raiz / "indice.db", resultados={v["file_id"]: r for v, r in VOTOS})
    (raiz / "entendimento.json").write_text(json.dumps(ENTENDIMENTO, ensure_ascii=False), encoding="utf-8")
    return raiz


@pytest.fixture
def config(pasta: Path) -> Settings:
    return Settings(
        indice=pasta / "indice.db",
        entendimento=pasta / "entendimento.json",
        servir_site=False,
        llm_api_key=SecretStr("chave-de-teste"),
        llm_api_key_ssm=None,
    )


@pytest.fixture
def con(config: Settings) -> Iterator[sqlite3.Connection]:
    conexao = sqlite3.connect(config.indice)
    conexao.row_factory = sqlite3.Row
    yield conexao
    conexao.close()


@pytest.fixture
def cliente(config: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(config)) as c:
        yield c


class Modelo:
    def __init__(self, resposta: dict[str, Any] | ModeloIndisponivel) -> None:
        self.resposta = resposta
        self.pedidos: list[dict[str, Any]] = []

    def __call__(self, _s: Settings, _c: str, pedido: dict[str, Any], timeout: float) -> dict[str, Any]:
        self.pedidos.append(pedido)
        if isinstance(self.resposta, ModeloIndisponivel):
            raise self.resposta
        return {"choices": [{"message": {"content": json.dumps(self.resposta, ensure_ascii=False)}}]}


def _usar_modelo(monkeypatch: pytest.MonkeyPatch, resposta: dict[str, Any] | ModeloIndisponivel) -> Modelo:
    falso = Modelo(resposta)
    monkeypatch.setattr(llm, "postar_chat", falso)
    return falso


# ---------- Tipos de argumento ----------


@pytest.mark.parametrize(
    ("texto", "tipo"),
    [
        ("Solicito a prorrogação do prazo para regularizar.", "prorrogacao_prazo"),
        ("Requer prazo para realizar a limpeza.", "prorrogacao_prazo"),
        ("O processo de regularização está em análise na Prefeitura.", "regularizacao_em_andamento"),
        ("O lote já foi limpo e roçado, conforme fotos em anexo.", "regularizou_depois"),
        ("A empresa possui alvará de localização e funcionamento.", "ja_regular"),
        ("Não havia mesas no local no momento da vistoria.", "nega_o_fato"),
        ("O imóvel está em processo de usucapião.", "questao_judicial"),
        ("Não sou mais o proprietário: o imóvel foi vendido.", "nao_responsavel"),
        ("Em momento algum fui notificado antes.", "sem_notificacao"),
        ("O auto é nulo por cerceamento de defesa.", "vicio_formal"),
        ("A multa é desproporcional e excessiva.", "razoabilidade"),
        ("Estou desempregado e com dificuldades financeiras.", "situacao_pessoal"),
        ("Alega matérias de ordem pessoal que não influenciam na ação fiscal.", "situacao_pessoal"),
        ("Eu desconhecia a exigência da lei.", "desconhecimento"),
        ("O passeio foi quebrado pela Copasa.", "culpa_de_terceiro"),
    ],
)
def test_classifica_os_argumentos_mais_comuns(texto: str, tipo: str) -> None:
    assert tipo in classificar(texto)


def test_argumento_sem_tipo_conhecido() -> None:
    assert classificar("Requer o cancelamento do auto.") == []


# ---------- Leitura do acervo ----------


@pytest.mark.parametrize(
    ("assunto", "pedido"),
    [
        ("Cancelamento do(s) auto(s) n° 20240049419AI", "cancelamento"),
        ("canceamento do auto no 20260027218an", "cancelamento"),
        ("Prorrogação de prazo para cumprir as exigências", "prazo"),
        ("pprroorrooggaaççããoo ddee pprraazzoo", "prazo"),
        ("cancelamento e prorrogação de prazo do(s) auto(s)", "ambos"),
        ("desinterdição relativa ao auto", None),
    ],
)
def test_pedido_pelo_assunto(assunto: str, pedido: str | None) -> None:
    assert pedido_do_assunto(assunto) == pedido


@pytest.mark.parametrize(
    ("dispositivo", "dias"),
    [
        ("DEFIRO o pedido, restando prorrogado por 90 dias o prazo", 90),
        ("concedendo-se mais cento e oitenta dias", 180),
        ("fica prorrogado o prazo do auto de 17/10/2023 a 14/04/2024.", 180),
        ("DEFIRO o pedido de prorrogação.", None),
    ],
)
def test_dias_prorrogados(dispositivo: str, dias: int | None) -> None:
    assert dias_prorrogados(dispositivo) == dias


def test_desfecho_separa_cancelamento_e_prazo() -> None:
    misto = "INDEFIRO o pedido de cancelamento e DEFIRO o pedido de prorrogação, restando prorrogado por 60 dias."
    resultado = desfecho("ambos", "deferido", misto)
    assert resultado is not None
    assert (resultado.cancelou, resultado.prorrogou, resultado.dias) == (False, True, 60)
    negado = desfecho("ambos", "indeferido", "INDEFIRO o pedido.")
    assert negado is not None
    assert (negado.cancelou, negado.prorrogou) == (False, False)
    assert desfecho("prazo", "nao_conhecido", "") is None
    assert desfecho("ambos", "deferido", "DEFIRO EM PARTE o pedido.") is None


def test_precedente_guarda_as_consideracoes_fiscais() -> None:
    texto = _texto(LIMPOU, MANTIDO, "CONHEÇO DA DEFESA e INDEFIRO o pedido.").replace(
        "O Defendente recorre do seguinte auto.\n",
        "O Defendente recorre do seguinte auto.\nque fez constar o seguinte em suas considerações\nfiscais:\n"
        "“Lote com mato alto e entulho.”\n",
    )
    p = precedente(texto, "Cancelamento do auto", "indeferido")
    assert p is not None
    assert p.consideracoes == "Lote com mato alto e entulho."


def test_consulta_pela_defesa_e_pelas_consideracoes() -> None:
    assert merito.consulta_do_caso("O lote foi limpo.", "Mato alto.") == (
        'defesa : ("lote"* OR "limpo"*) OR consideracoes : ("mato"* OR "alto"*)'
    )
    assert merito.consulta_do_caso("O lote foi limpo.") == 'defesa : ("lote"* OR "limpo"*)'
    assert merito.consulta_do_caso("é o", "") == ""


def test_voto_sem_analise_de_merito_nao_e_precedente() -> None:
    assert precedente(_texto(LIMPOU, "deixo de analisar.", "NÃO CONHEÇO."), "Cancelamento", "indeferido") is None
    assert precedente("texto sem as seções", "Cancelamento", "indeferido") is None


def test_indice_guarda_os_precedentes_de_merito(con: sqlite3.Connection) -> None:
    linhas = con.execute("SELECT pedido, count(*), sum(cancelou), sum(prorrogou) FROM merito GROUP BY 1").fetchall()
    assert {tuple(linha) for linha in linhas} == {
        ("cancelamento", 8, 2, None),
        ("prazo", 6, None, 4),
        ("ambos", 5, 0, 5),
    }
    pedidos = con.execute("SELECT pedido, count(*) FROM pedidos GROUP BY 1").fetchall()
    # Com o 14, sem mérito analisado.
    assert {tuple(linha) for linha in pedidos} == {("cancelamento", 9), ("prazo", 6), ("ambos", 5)}
    linha = con.execute("SELECT infracao, tipos, dias, merito FROM merito WHERE file_id = 'm13'").fetchone()
    assert linha["infracao"] == chave_infracao(INFRACAO)
    assert set(linha["tipos"].split()) >= {"prorrogacao_prazo", "regularizou_depois"}
    assert linha["dias"] == 60
    assert linha["merito"].startswith("cabe conceder")


# ---------- Painel de precedentes ----------


def test_precedentes_so_do_mesmo_pedido_e_da_mesma_infracao(cliente: TestClient) -> None:
    resposta = cliente.get("/api/relator/precedentes", params={"infracao": INFRACAO, "pedido": "cancelamento"})
    assert resposta.status_code == 200
    (painel,) = resposta.json()["paineis"]
    # Votos 1 a 6 e o 20 (infração cortada no acervo); nem os de "ambos" nem o 19, de outra infração.
    assert (painel["alvo"], painel["votos"], painel["acolhidos"], painel["dias_mais_comuns"]) == (
        "cancelamento",
        7,
        1,
        None,
    )
    primeiro = painel["argumentos"][0]
    assert (primeiro["tipo"], primeiro["votos"]) == ("regularizou_depois", 7)
    assert primeiro["exemplo"]["desfecho"] == "mantido"
    assert primeiro["exemplo"]["drive_view_url"].startswith("https://drive.google.com/")


def test_pedido_de_cancelamento_e_prazo_usa_so_os_votos_com_os_dois(cliente: TestClient) -> None:
    cancelamento, prazo = cliente.get(
        "/api/relator/precedentes", params={"infracao": INFRACAO, "pedido": "ambos"}
    ).json()["paineis"]
    assert (cancelamento["alvo"], cancelamento["votos"], cancelamento["acolhidos"]) == ("cancelamento", 5, 0)
    assert (prazo["alvo"], prazo["votos"], prazo["acolhidos"], prazo["dias_mais_comuns"]) == ("prazo", 5, 5, 90)


def test_lista_filtra_pelo_resultado_e_inclui_os_nao_conhecidos(cliente: TestClient) -> None:
    def pedir(**params: Any) -> dict[str, Any]:
        resposta = cliente.get(
            "/api/relator/precedentes", params={"infracao": INFRACAO, "pedido": "cancelamento", **params}
        )
        assert resposta.status_code == 200
        corpo: dict[str, Any] = resposta.json()
        return corpo

    todos = pedir()
    # O 14 não teve mérito analisado, mas é precedente da lista; o 19 é de outra infração.
    assert todos["contagem"] == {"deferido": 1, "indeferido": 6, "nao_conhecido": 1}
    assert (todos["filtro"], todos["total"]) == (None, 8)
    assert {c["file_id"] for c in todos["casos"]} == {"m1", "m2", "m3", "m4", "m5", "m6", "m14", "m20"}
    deferidos = pedir(resultado="deferido")
    assert (deferidos["filtro"], deferidos["total"]) == ("deferido", 1)
    assert [(c["file_id"], c["grupo"]) for c in deferidos["casos"]] == [("m6", "deferido")]
    assert deferidos["casos"][0]["drive_view_url"].startswith("https://drive.google.com/")
    assert [c["file_id"] for c in pedir(resultado="nao_conhecido")["casos"]] == ["m14"]
    # A contagem não muda com o filtro.
    assert deferidos["contagem"] == todos["contagem"]
    pagina = pedir(resultado="indeferido", inicio=4, limite=4)
    assert (pagina["total"], len(pagina["casos"])) == (6, 2)


def test_infracao_cortada_no_auto(cliente: TestClient) -> None:
    def votos(infracao: str) -> int:
        resposta = cliente.get("/api/relator/precedentes", params={"infracao": infracao, "pedido": "cancelamento"})
        return int(resposta.json()["paineis"][0]["votos"])

    assert votos(INFRACAO[:40]) == 7
    # Curta demais para identificar a infração: só o texto igual.
    assert votos("DEIXAR DE ROÇAR") == 0
    assert votos(OUTRA_INFRACAO) == 1


def test_precedentes_validam_o_pedido(cliente: TestClient) -> None:
    resposta = cliente.get("/api/relator/precedentes", params={"infracao": INFRACAO, "pedido": "multa"})
    assert resposta.status_code == 422
    params = {"infracao": INFRACAO, "pedido": "prazo"}
    assert cliente.get("/api/relator/precedentes", params={**params, "resultado": "talvez"}).status_code == 422
    assert cliente.get("/api/relator/precedentes", params={**params, "limite": 51}).status_code == 422


# ---------- Fundamentação ----------

PEDIDO = {
    "infracao": INFRACAO,
    "pedido": "ambos",
    "argumentos": [LIMPOU, PRAZO],
    "consideracoes": "Lote com mato alto. Contato: 31 99999-8888.",
}


def _enviado(modelo: Modelo) -> str:
    return str(modelo.pedidos[-1]["messages"][1]["content"])


def test_fundamentacao_num_so_texto(cliente: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    modelo = _usar_modelo(
        monkeypatch,
        {
            "decisoes": {"cancelamento": "rejeitar", "prazo": "acolher"},
            "texto": "A limpeza posterior não afasta a infração.\n\nCabe   conceder o prazo.\n\n\n",
            "enfrentados": [2, 9],
            "fontes": ["P1", "P99"],
            "motivo_divergencia": "não houve",
        },
    )
    resposta = cliente.post("/api/relator/fundamentos", json=PEDIDO)
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["texto"] == "A limpeza posterior não afasta a infração.\n\nCabe conceder o prazo."
    cancelamento, prazo = corpo["decisoes"]
    # Pedido de cancelamento e prazo: só os votos com os dois pedidos.
    assert (cancelamento["alvo"], cancelamento["votos"], cancelamento["acolhidos"]) == ("cancelamento", 5, 0)
    assert (cancelamento["tendencia"], cancelamento["decisao"], cancelamento["diverge"]) == (
        "rejeitar",
        "rejeitar",
        False,
    )
    assert (prazo["alvo"], prazo["tendencia"], prazo["decisao"]) == ("prazo", "acolher", "acolher")
    # Sem divergência, o motivo não vale.
    assert corpo["motivo_divergencia"] is None
    assert [(a["n"], a["igual"], a["enfrentado"]) for a in corpo["argumentos"]] == [(1, True, False), (2, True, True)]
    # Fonte que não foi enviada não vale.
    assert [f["id"] for f in corpo["fontes"]] == ["P1"]
    assert corpo["sugestao"] == {"cancelar": False, "prorrogar": True, "dias": 90}
    assert corpo["aviso"] is None
    enviado = _enviado(modelo)
    assert "[TELEFONE]" in enviado
    assert "99999-8888" not in enviado
    assert '<pedido alvo="cancelamento"' in enviado
    assert 'tendencia="rejeitar"' in enviado
    assert '<argumento n="2" pedido="prazo"' in enviado
    assert "<analise>" in enviado
    assert "<vade_mecum" in enviado


def test_so_os_argumentos_com_precedente_igual_vao_ao_modelo(
    cliente: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sem_igual = "Alega que o fiscal foi grosseiro e que chovia muito naquela tarde."
    modelo = _usar_modelo(monkeypatch, {"decisoes": {"cancelamento": "rejeitar"}, "texto": "Texto."})
    corpo = cliente.post(
        "/api/relator/fundamentos",
        json={**PEDIDO, "pedido": "cancelamento", "argumentos": [LIMPOU, sem_igual]},
    ).json()
    assert [(a["igual"], a["tipos"]) for a in corpo["argumentos"]] == [(True, ["regularizou_depois"]), (False, [])]
    enviado = _enviado(modelo)
    assert "o lote já foi limpo" in enviado
    assert "grosseiro" not in enviado


def test_so_os_argumentos_de_mais_votos_iguais_vao_ao_modelo(
    cliente: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(merito, "MAX_ENFRENTADOS", 1)
    modelo = _usar_modelo(monkeypatch, {"decisoes": {}, "texto": "Texto.", "enfrentados": [1, 2]})
    corpo = cliente.post("/api/relator/fundamentos", json=PEDIDO).json()
    assert [(a["igual"], a["enviado"], a["enfrentado"]) for a in corpo["argumentos"]] == [
        (True, True, True),
        (True, False, False),
    ]
    assert '<argumento n="2"' not in _enviado(modelo)


def test_ids_dos_precedentes_nao_ficam_no_texto(cliente: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    texto = "A limpeza posterior não afasta a infração [P1] [P1].\n\nPor fim, cabe o prazo [P9]."
    _usar_modelo(monkeypatch, {"decisoes": {}, "texto": texto, "fontes": []})
    corpo = cliente.post("/api/relator/fundamentos", json=PEDIDO).json()
    assert corpo["texto"] == "A limpeza posterior não afasta a infração.\n\nPor fim, cabe o prazo."
    # Os citados contam como fontes, mesmo sem o modelo listá-los.
    assert [f["id"] for f in corpo["fontes"]] == ["P1"]
    assert corpo["aviso"] is None


class FalaDePrecedentes(Modelo):
    """Na primeira resposta fala de casos análogos; na segunda, se pedida, não."""

    def __init__(self, segunda: str) -> None:
        super().__init__({})
        self.segunda = segunda

    def __call__(self, _s: Settings, _c: str, pedido: dict[str, Any], timeout: float) -> dict[str, Any]:
        texto = "Nos casos análogos, a prorrogação foi concedida." if not self.pedidos else self.segunda
        self.resposta = {"decisoes": {}, "texto": texto}
        return super().__call__(_s, _c, pedido, timeout)


def test_texto_que_fala_de_precedentes_e_refeito(cliente: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    falso = FalaDePrecedentes("O processo de regularização em andamento justifica a prorrogação.")
    monkeypatch.setattr(llm, "postar_chat", falso)
    corpo = cliente.post("/api/relator/fundamentos", json=PEDIDO).json()
    assert corpo["texto"] == "O processo de regularização em andamento justifica a prorrogação."
    assert corpo["aviso"] is None
    assert len(falso.pedidos) == 2
    assert "<correcao>" in falso.pedidos[1]["messages"][1]["content"]
    assert "casos análogos" in falso.pedidos[1]["messages"][1]["content"]


def test_se_continuar_falando_de_precedentes_vem_com_aviso(
    cliente: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    falso = FalaDePrecedentes("Seguindo a prática adotada pelas Juntas, concedo o prazo.")
    monkeypatch.setattr(llm, "postar_chat", falso)
    corpo = cliente.post("/api/relator/fundamentos", json=PEDIDO).json()
    # Só uma nova tentativa.
    assert len(falso.pedidos) == 2
    assert "revise" in corpo["aviso"]


def test_id_usado_como_nome_vira_referencia(cliente: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _usar_modelo(monkeypatch, {"decisoes": {}, "texto": "O precedente P2 demonstra que a limpeza não basta."})
    corpo = cliente.post("/api/relator/fundamentos", json=PEDIDO).json()
    # A frase não quebra; e como fala de precedente, vem o aviso.
    assert corpo["texto"].startswith("O precedente do Protocolo nº ")
    assert "revise" in corpo["aviso"]


@pytest.mark.parametrize(
    ("protocolo", "data", "esperado"),
    [
        ("31.1/2025-00", "2025-03-10", "Protocolo nº 31.1/2025-00, de 10/03/2025"),
        ("31.1/2025-00", None, "Protocolo nº 31.1/2025-00"),
        ("", "2025-03-10", "voto de 10/03/2025"),
    ],
)
def test_referencia_do_precedente(protocolo: str, data: str | None, esperado: str) -> None:
    fonte = PrecedenteCitado(
        id="P1", file_id="x", protocolo=protocolo, data=data, desfecho="mantido", trecho="", drive_view_url=None
    )
    assert merito.referencia(fonte) == esperado


def test_consideracoes_parecidas_dao_a_tendencia(cliente: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    modelo = _usar_modelo(monkeypatch, {"decisoes": {"cancelamento": "rejeitar"}, "texto": "Texto."})
    corpo = cliente.post(
        "/api/relator/fundamentos",
        json={**PEDIDO, "pedido": "cancelamento", "consideracoes": "Lote com mato alto e lixo acumulado."},
    ).json()
    (decisao,) = corpo["decisoes"]
    # Só os votos com considerações parecidas (1 a 5 mantiveram; o 6 tem outras palavras).
    assert (decisao["semelhantes"], decisao["semelhantes_acolhidos"], decisao["tendencia"]) == (5, 0, "rejeitar")
    enviado = _enviado(modelo)
    assert "<consideracoes_do_precedente>Constatado lote com mato alto" in enviado


def test_sem_consideracoes_compara_a_defesa(con: sqlite3.Connection, config: Settings) -> None:
    pedido = PedidoFundamentos.model_validate({**PEDIDO, "pedido": "cancelamento", "consideracoes": ""})
    (frente,) = merito.analisar(con, config, pedido).frentes
    assert frente.semelhantes > 0
    assert len(frente.parecidos) == 3


def test_divergencia_da_maioria_fica_marcada(cliente: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _usar_modelo(
        monkeypatch,
        {
            "decisoes": {"cancelamento": "acolher"},
            "texto": "O lote estava limpo na data da vistoria.",
            "enfrentados": [1],
            "fontes": ["P1"],
            "motivo_divergencia": "As fotos são anteriores à vistoria.",
        },
    )
    corpo = cliente.post(
        "/api/relator/fundamentos", json={**PEDIDO, "pedido": "cancelamento", "argumentos": [LIMPOU]}
    ).json()
    (decisao,) = corpo["decisoes"]
    assert (decisao["decisao"], decisao["diverge"]) == ("acolher", True)
    assert corpo["motivo_divergencia"] == "As fotos são anteriores à vistoria."
    assert corpo["sugestao"]["cancelar"] is True


def test_sem_modelo_vem_a_tendencia_e_um_aviso(cliente: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _usar_modelo(monkeypatch, ModeloIndisponivel("HTTP 401", status=401))
    corpo = cliente.post("/api/relator/fundamentos", json=PEDIDO).json()
    assert [d["decisao"] for d in corpo["decisoes"]] == ["rejeitar", "acolher"]
    assert corpo["texto"] == ""
    assert corpo["fontes"]
    assert "maioria dos precedentes" in corpo["aviso"]


def test_resposta_sem_texto_segue_a_tendencia(cliente: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _usar_modelo(monkeypatch, {"decisoes": {"cancelamento": "acolher", "prazo": "talvez"}, "texto": 3})
    corpo = cliente.post("/api/relator/fundamentos", json=PEDIDO).json()
    assert [d["decisao"] for d in corpo["decisoes"]] == ["rejeitar", "acolher"]
    assert "não escreveu" in corpo["aviso"]


def _pedido_grande() -> PedidoFundamentos:
    longo = "O lote já foi limpo e roçado, conforme fotos em anexo, e a defesa insiste nisso. " * 18
    return PedidoFundamentos.model_validate(
        {**PEDIDO, "argumentos": [f"{n} {longo}" for n in range(8)], "consideracoes": "Terreno com mato. " * 550}
    )


def test_mensagem_cabe_no_limite_do_servico(
    con: sqlite3.Connection, config: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(merito, "LIMITE_CARACTERES", 8000)
    caso = merito.analisar(con, config, _pedido_grande())
    completa = merito._mensagem(caso)
    opcoes = merito.mensagens(caso)
    assert len(completa) + len(merito.PROMPT_FUNDAMENTOS) > merito.LIMITE_CARACTERES
    assert len(opcoes[0]) + len(merito.PROMPT_FUNDAMENTOS) <= merito.LIMITE_CARACTERES
    assert opcoes == sorted(opcoes, key=len, reverse=True)


def test_mensagem_pequena_vai_inteira(con: sqlite3.Connection, config: Settings) -> None:
    caso = merito.analisar(con, config, PedidoFundamentos.model_validate(PEDIDO))
    assert merito.mensagens(caso)[0] == merito._mensagem(caso)


class RecusaOGrande(Modelo):
    """Recusa (HTTP 413) a primeira mensagem, como o Groq acima do limite por minuto."""

    def __call__(self, _s: Settings, _c: str, pedido: dict[str, Any], timeout: float) -> dict[str, Any]:
        if not self.pedidos:
            self.pedidos.append(pedido)
            raise ModeloIndisponivel("HTTP 413", status=413, codigo="rate_limit_exceeded")
        return super().__call__(_s, _c, pedido, timeout)


def test_pedido_grande_demais_tenta_a_mensagem_menor(cliente: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    falso = RecusaOGrande({"decisoes": {"cancelamento": "rejeitar", "prazo": "acolher"}, "texto": "Texto um."})
    monkeypatch.setattr(llm, "postar_chat", falso)
    corpo = cliente.post("/api/relator/fundamentos", json=_pedido_grande().model_dump()).json()
    tamanhos = [len(p["messages"][1]["content"]) for p in falso.pedidos]
    assert len(tamanhos) == 2
    assert tamanhos[1] < tamanhos[0]
    assert corpo["texto"] == "Texto um."


def test_recusa_do_tamanho_sem_mensagem_menor_vira_aviso(cliente: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    falso = _usar_modelo(monkeypatch, ModeloIndisponivel("HTTP 413", status=413))
    corpo = cliente.post("/api/relator/fundamentos", json=_pedido_grande().model_dump()).json()
    tamanhos = [len(p["messages"][1]["content"]) for p in falso.pedidos]
    assert len(tamanhos) > 2
    assert tamanhos == sorted(set(tamanhos), reverse=True)
    assert "maioria dos precedentes" in corpo["aviso"]


def test_argumento_raro_nao_tem_precedente_igual(con: sqlite3.Connection, config: Settings) -> None:
    pedido = PedidoFundamentos.model_validate(
        {**PEDIDO, "pedido": "cancelamento", "argumentos": ["Requer o cancelamento."]}
    )
    (argumento,) = merito.analisar(con, config, pedido).argumentos
    assert (argumento.tipos, argumento.igual, argumento.exemplo) == ([], False, None)


def test_fundamentos_validam_a_entrada(cliente: TestClient) -> None:
    assert cliente.post("/api/relator/fundamentos", json={**PEDIDO, "argumentos": []}).status_code == 422
    assert cliente.post("/api/relator/fundamentos", json={**PEDIDO, "argumentos": ["x"] * 9}).status_code == 422


def test_consulta_fts_usa_prefixos_sem_palavras_vazias() -> None:
    assert (
        merito.consulta_fts("Que o lote já foi limpo, conforme fotos.")
        == '"lote"* OR "limpo"* OR "conform"* OR "fotos"*'
    )
    assert merito.consulta_fts("é o") == ""


SO_PRAZO = {**PEDIDO, "pedido": "prazo", "argumentos": [PRAZO]}


class Respostas(Modelo):
    """Responde, em ordem, os textos dados, com as decisões dadas."""

    def __init__(self, decisoes: dict[str, str], *textos: str) -> None:
        super().__init__({})
        self.decisoes = decisoes
        self.textos = textos

    def __call__(self, _s: Settings, _c: str, pedido: dict[str, Any], timeout: float) -> dict[str, Any]:
        self.resposta = {"decisoes": self.decisoes, "texto": self.textos[min(len(self.pedidos), len(self.textos) - 1)]}
        return super().__call__(_s, _c, pedido, timeout)


def test_a_mensagem_diz_se_a_defesa_alegou_cumprimento(cliente: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    falso = _usar_modelo(monkeypatch, {"decisoes": {}, "texto": "Texto."})
    cliente.post("/api/relator/fundamentos", json=PEDIDO)
    assert '<defesa alegou_cumprimento="sim"/>' in _enviado(falso)
    cliente.post("/api/relator/fundamentos", json=SO_PRAZO)
    assert '<defesa alegou_cumprimento="nao"/>' in _enviado(falso)


def test_cumprimento_que_a_defesa_nao_alegou_e_retirado(cliente: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    falso = Respostas(
        {"prazo": "acolher"},
        "O cumprimento posterior da exigência não afasta a infração. Concedo a prorrogação.",
        "O processo de regularização em andamento justifica a prorrogação.",
    )
    monkeypatch.setattr(llm, "postar_chat", falso)
    corpo = cliente.post("/api/relator/fundamentos", json=SO_PRAZO).json()
    assert len(falso.pedidos) == 2
    assert "não alegou" in _enviado(falso)
    assert corpo["texto"] == "O processo de regularização em andamento justifica a prorrogação."
    assert corpo["aviso"] is None


def test_texto_que_contraria_a_decisao_e_refeito(cliente: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    falso = Respostas(
        {"prazo": "acolher"},
        "O interessado não comprovou a regularização. Concedo a prorrogação.",
        "O interessado não comprovou a regularização. Concedo a prorrogação.",
    )
    monkeypatch.setattr(llm, "postar_chat", falso)
    corpo = cliente.post("/api/relator/fundamentos", json=SO_PRAZO).json()
    assert "a decisão é acolher" in _enviado(falso)
    # Continuou contraditório: fica com aviso.
    assert "revise" in corpo["aviso"]


@pytest.mark.parametrize(
    ("texto", "decisoes", "cumpriu", "esperado"),
    [
        ("O cumprimento posterior não enseja o cancelamento.", {"prazo": "acolher"}, False, "não alegou"),
        ("O cumprimento posterior não enseja o cancelamento.", {"cancelamento": "rejeitar"}, True, None),
        ("Concedo a prorrogação para o cumprimento da exigência.", {"prazo": "acolher"}, False, None),
        ("Embora não tenha cumprido a exigência, concedo a prorrogação.", {"prazo": "acolher"}, False, None),
        ("A exigência já foi cumprida após a autuação.", {"prazo": "acolher"}, False, "não alegou"),
        ("Por isso, concedo a prorrogação do prazo.", {"prazo": "rejeitar"}, False, "rejeitar o prazo"),
        ("Assim, determino o cancelamento do auto.", {"cancelamento": "rejeitar"}, False, "manter o auto"),
        ("Não há prova do alegado; mantenho o auto.", {"cancelamento": "rejeitar"}, False, None),
    ],
)
def test_problemas_do_texto(texto: str, decisoes: dict[str, str], cumpriu: bool, esperado: str | None) -> None:
    tipos = [merito.CUMPRIU] if cumpriu else []
    caso = merito._Caso("", [], [merito._Argumento(1, "x", "prazo", tipos, 0, 0, None)], [])
    achados = merito.problemas(texto, caso, decisoes)
    if esperado is None:
        assert achados == []
    else:
        assert len(achados) == 1
        assert esperado in achados[0]


def test_quebra_de_linha_escapada_vira_paragrafo(cliente: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _usar_modelo(monkeypatch, {"decisoes": {}, "texto": "Primeiro.\\n\\nSegundo."})
    assert cliente.post("/api/relator/fundamentos", json=PEDIDO).json()["texto"] == "Primeiro.\n\nSegundo."
