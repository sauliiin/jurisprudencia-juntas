"""O avaliar_merito.py: casos tirados do índice, métricas, amostra e a execução com modelo falso."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

import avaliar_merito as av
from api.config import Settings
from api.indice import gerar_indice
from api.services import llm

INFRACAO = "DEIXAR DE ROÇAR OU LIMPAR TERRENO NÃO EDIFICADO COM FRENTE PARA LOGRADOURO PÚBLICO"
LIMPOU = "Que o lote já foi limpo, conforme fotos em anexo."
PRAZO = "Solicito a prorrogação do prazo por mais 90 dias para limpar o lote."


def _voto(n: int, assunto: str, defesa: str, analise: str, dispositivo: str) -> dict[str, Any]:
    texto = (
        "RELATÓRIO\nConsiderações fiscais: Lote com mato alto na data da vistoria.\n"
        f"Em sua defesa, o recorrente alega o seguinte:\n{defesa}\nFUNDAMENTAÇÃO\n"
        f"Quanto ao mérito, {analise}\nDISPOSITIVO DA DECISÃO\n{dispositivo}\nBelo Horizonte, 10 de março de 2025."
    )
    return {
        "file_id": f"a{n}",
        "nome_arquivo": f"a{n}.pdf",
        "instancia": "1a_instancia",
        "decisao_instancia": "Decisão de 1ª instância",
        "protocolo": f"31.0000{n:03d}/2025-00",
        "assunto": assunto,
        "texto": texto,
        "autos": [{"numero": f"202500000{n:02d}AN", "infracao": INFRACAO, "lei": "LEI 10534/12"}],
    }


INDEFERE = "Pelo exposto, CONHEÇO DA DEFESA e INDEFIRO o pedido."
CANCELA = "Pelo exposto, CONHEÇO e DEFIRO o pedido, restando cancelado o auto."
PRORROGA = "CONHEÇO e DEFIRO o pedido, prorrogando o prazo por 90 dias."
VOTOS: list[tuple[dict[str, Any], str]] = [
    *[(_voto(i, "Cancelamento do auto", LIMPOU, "a limpeza posterior não afasta.", INDEFERE), "indeferido")
      for i in range(1, 5)],
    (_voto(5, "Cancelamento do auto", LIMPOU, "o lote estava limpo na vistoria.", CANCELA), "deferido"),
    *[(_voto(i, "Prorrogação de prazo", PRAZO, "cabe conceder o prazo pedido.", PRORROGA), "deferido")
      for i in range(6, 9)],
    (_voto(9, "Prorrogação de prazo", PRAZO, "não há justificativa para dilatar.", INDEFERE), "indeferido"),
]  # fmt: skip


@pytest.fixture(scope="module")
def indice(tmp_path_factory: pytest.TempPathFactory) -> Path:
    caminho = tmp_path_factory.mktemp("avaliar") / "indice.db"
    gerar_indice([v for v, _ in VOTOS], caminho, resultados={v["file_id"]: r for v, r in VOTOS})
    return caminho


@pytest.fixture
def con(indice: Path) -> Iterator[sqlite3.Connection]:
    conexao = sqlite3.connect(indice)
    conexao.row_factory = sqlite3.Row
    yield conexao
    conexao.close()


def test_carrega_os_casos_com_considerações_e_desfecho(con: sqlite3.Connection) -> None:
    casos = {c.file_id: c for c in av.carregar_casos(con)}
    assert len(casos) == 9
    assert casos["a5"].desfechos == {"cancelamento": True}
    assert casos["a9"].desfechos == {"prazo": False}
    assert casos["a1"].pedido == "cancelamento"
    assert casos["a1"].consideracoes == "Lote com mato alto na data da vistoria."
    assert "regularizou_depois" in casos["a1"].tipos


def test_taxas() -> None:
    assert av._taxas([(True, True), (False, True), (False, False), (True, False)]) == {
        "casos": 4,
        "acerto": 0.5,
        "acolher_precisao": 0.5,
        "acolher_revocacao": 0.5,
    }
    assert av._taxas([])["acerto"] == 0.0


def test_contagem_sem_o_proprio_voto(con: sqlite3.Connection) -> None:
    relatorio = av.avaliar_contagem(con, av.carregar_casos(con))
    cancelamento, prazo = relatorio["cancelamento"], relatorio["prazo"]
    assert cancelamento["taxa_acolhidos"] == 0.2
    # A maioria nega o cancelamento: erra só o deferido.
    assert cancelamento["maioria_da_infracao"]["acerto"] == 0.8
    # Prazo: 3 de 4 deferidos; sem o próprio voto, cada deferido ainda vê maioria de deferidos.
    assert prazo["maioria_da_infracao"]["acolher_revocacao"] == 1.0


def test_amostra_equilibra_alvo_e_desfecho(con: sqlite3.Connection) -> None:
    escolhidos = av.amostra(av.carregar_casos(con), 4)
    assert sorted((next(iter(c.desfechos.items()))) for c in escolhidos) == [
        ("cancelamento", False),
        ("cancelamento", True),
        ("prazo", False),
        ("prazo", True),
    ]
    assert av.amostra(av.carregar_casos(con), 4) == escolhidos


def test_normas_sem_fonte() -> None:
    material = "Conforme a Lei 10.534/12 e o Decreto 16.881/18."
    assert av.normas_sem_fonte("Nos termos da Lei nº 10534/12.", material) == []
    assert av.normas_sem_fonte("Aplica-se a Lei 8.616/03.", material) == ["Lei 8.616/03"]


def test_com_modelo_falso_e_gravacao(indice: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    resposta = {"fundamentos": [{"n": 1, "decisao": "rejeitar", "paragrafo": "Não assiste razão.", "fontes": []}]}

    def falso(_s: Settings, _c: str, _p: dict[str, Any], timeout: float) -> dict[str, Any]:
        return {"choices": [{"message": {"content": json.dumps(resposta)}}]}

    monkeypatch.setattr(llm, "postar_chat", falso)
    monkeypatch.setattr(
        av,
        "Settings",
        lambda: Settings(indice=indice, servir_site=False, llm_api_key=SecretStr("x"), llm_api_key_ssm=None),
    )
    saida = tmp_path / "resultado.json"
    assert av.main(["--com-ia", "4", "--pausa", "0", "--saida", str(saida)]) == 0
    relatorio = json.loads(saida.read_text(encoding="utf-8"))
    metricas = relatorio["com_ia"]["metricas"]
    assert (metricas["casos"], metricas["sem_modelo"]) == (4, 0)
    # O modelo falso rejeita tudo: acerta os dois negados.
    assert metricas["decisao_da_ia"]["acerto"] == 0.5
    assert metricas["paragrafos_com_norma_sem_fonte"] == 0
    # Só ids e métricas: o texto das defesas não vai para o relatório.
    assert LIMPOU not in saida.read_text(encoding="utf-8")
