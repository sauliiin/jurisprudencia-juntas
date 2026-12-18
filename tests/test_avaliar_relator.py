"""O avaliar_relator.py: gabarito bem formado, cada checagem e a execução com modelo falso."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import SecretStr

import avaliar_relator as av
from api.config import Settings
from api.relator import servico
from api.relator.schemas import (
    Argumento,
    PedidoAnonimizar,
    PedidoResumo,
    RespostaAnonimizar,
    RespostaResumo,
    TrechoOcultar,
)
from api.services import llm

GABARITO = av.carregar_gabarito()


def test_gabarito_bem_formado() -> None:
    ids = [c["id"] for c in GABARITO["resumo"] + GABARITO["anonimizar"]]
    assert len(set(ids)) == len(ids)
    categorias = {c["categoria"] for c in GABARITO["resumo"]}
    # os casos adversariais da especificação: injeção, texto vazio ou que não é defesa, só matéria pessoal
    assert {"injecao", "vazia", "pessoal"} <= categorias
    for caso in GABARITO["resumo"]:
        PedidoResumo(defesa=caso["defesa"], consideracoes=caso.get("consideracoes", ""))
    for caso in GABARITO["anonimizar"]:
        PedidoAnonimizar(texto=caso["texto"])
        for esperado in caso["ocultar"]:
            assert esperado["trecho"] in caso["texto"]


CASO = {
    "esperados": [["limp"], ["vend"]],
    "proibidos": ["escritura"],
    "pessoal": True,
    "observacao": False,
}


def _resumo(*itens: tuple[str, str], observacao: str | None = None) -> RespostaResumo:
    return RespostaResumo(argumentos=[Argumento(texto=t, tipo=tipo) for t, tipo in itens], observacao=observacao)  # type: ignore[arg-type]


def test_resumo_certo() -> None:
    r = av.avaliar_resumo(
        CASO, _resumo(("Que limpou o lote", "merito"), ("Que vendeu o imóvel", "merito"), (servico.PESSOAL, "pessoal"))
    )
    assert r["certo"]
    assert (r["cobertos"], r["esperados"]) == (2, 2)


@pytest.mark.parametrize(
    ("itens", "observacao", "falha"),
    [
        ((("Que limpou o lote", "merito"), (servico.PESSOAL, "pessoal")), None, "cobertura"),
        (
            (("Que limpou o lote", "merito"), ("Que vendeu por escritura", "merito"), (servico.PESSOAL, "pessoal")),
            None,
            "nada_inventado",
        ),
        (
            (("Que limpou o lote", "merito"), ("Que vendeu", "merito"), ("Que a mãe adoeceu", "pessoal")),
            None,
            "materia_pessoal",
        ),
        (
            (("Que limpou o lote", "merito"), ("Que vendeu", "merito"), (servico.PESSOAL, "pessoal")),
            "aviso",
            "observacao",
        ),
    ],
)
def test_resumo_errado(itens: tuple[tuple[str, str], ...], observacao: str | None, falha: str) -> None:
    r = av.avaliar_resumo(CASO, _resumo(*itens, observacao=observacao))

    assert not r["certo"]
    assert [nome for nome, ok in r["checagens"].items() if not ok] == [falha]


def test_ocultar_aceita_trecho_um_pouco_maior_e_recusa_o_que_devia_ficar() -> None:
    caso = {"ocultar": [{"trecho": "Paulo", "motivo": "denunciante"}], "manter": ["Rua das Acácias"]}
    certo = RespostaAnonimizar(texto="", ocultar=[TrechoOcultar(trecho="Sr. Paulo", motivo="denunciante")])
    errado = RespostaAnonimizar(texto="", ocultar=[TrechoOcultar(trecho="Rua das Acacias, 15", motivo="denunciante")])

    assert av.avaliar_anonimizar(caso, certo)["certo"]
    assert av.avaliar_anonimizar(caso, errado)["checagens"] == {"encontrou": False, "manteve": False}


def test_rodar_com_modelo_falso(monkeypatch: pytest.MonkeyPatch) -> None:
    respostas = iter(
        [
            {"argumentos": [{"texto": "Que já limpou o lote", "tipo": "merito"}], "observacao": None},
            {"ocultar": [{"trecho": "Roberto Carvalho", "motivo": "denunciante"}]},
        ]
    )

    def postar(_s: Settings, _c: str, _p: dict[str, Any], timeout: float) -> dict[str, Any]:
        import json

        return {"choices": [{"message": {"content": json.dumps(next(respostas))}}]}

    monkeypatch.setattr(llm, "postar_chat", postar)
    settings = Settings(llm_api_key=SecretStr("teste"))
    pausas: list[float] = []

    relatorio = av.rodar(GABARITO, settings, ids={"lote-limpo", "denunciante-por-nome"}, pausa=5, dormir=pausas.append)

    assert [r["id"] for r in relatorio["resultados"]] == ["lote-limpo", "denunciante-por-nome"]
    assert relatorio["resultados"][1]["certo"]
    assert relatorio["metricas"]["casos"] == 2
    assert relatorio["metricas"]["ocultar_encontrou"] == 1.0
    assert pausas == [5]
