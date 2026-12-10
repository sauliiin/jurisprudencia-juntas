"""Serviços que as ferramentas do agente usam: legislação, citações do SIF, contagem e BM25."""

from __future__ import annotations

from pathlib import Path

import pytest

from api.citacoes import citacoes, norma_citada, numero_artigo
from api.config import Settings
from api.db import conectar
from api.indice import gerar_indice
from api.services import busca, legislacao, resultados
from api.services.bm25 import IndiceBm25, termos


@pytest.fixture(autouse=True)
def _limpa_cache():
    legislacao._carregar.cache_clear()
    yield
    legislacao._carregar.cache_clear()


# ---------- Citações (api/citacoes.py) ----------


def test_citacoes_do_sif() -> None:
    assert citacoes("LEI 9725/09 - ART. 31, DECRETO 13842/10, ARTS. 84, CAPUT E 89") == {
        (("lei", 9725), "31"),
        (("decreto", 13842), "84"),
        (("decreto", 13842), "89"),
    }
    assert citacoes("LEI 8616/03, ARTS. 41 A 43, § 2º") == {(("lei", 8616), n) for n in ("41", "42", "43")}
    assert citacoes("LEI 9725/09 - ART. 45-A") == {(("lei", 9725), "45-A")}
    assert citacoes("sem norma") == set()


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Lei nº 9.725/09", ("lei", 9725)),
        ("Decreto 16.881", ("decreto", 16881)),
        ("DEC. 13842", ("decreto", 13842)),
        ("Constituição Federal", None),
    ],
)
def test_norma_citada(texto: str, esperado) -> None:
    assert norma_citada(texto) == esperado


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [("art. 45-A", "45-A"), ("45A", "45-A"), ("12º", "12"), ("Artigo 7", "7"), ("caput", None)],
)
def test_numero_artigo(texto: str, esperado) -> None:
    assert numero_artigo(texto) == esperado


# ---------- Legislação ----------


def test_vigente_tira_os_trechos_riscados() -> None:
    texto = "Art. 1 - novo.\n\nantigo riscado\n\nfim"
    inicio_risco = texto.index("antigo")
    riscado = [[inicio_risco, inicio_risco + len("antigo riscado")], [500, 600]]
    assert legislacao.vigente(texto, 0, len(texto), riscado) == "Art. 1 - novo.\n\nfim"


def test_artigo_na_redacao_vigente(settings: Settings) -> None:
    leg = legislacao.carregar(settings)
    [art] = leg.artigo("Lei nº 9.725/09", "art. 18")
    assert art.titulo == "Lei 9.725, Art. 18"
    assert "Alvará de Construção" in art.texto
    assert "Redação antiga" not in art.texto
    assert art.link == "https://drive.google.com/file/d/leg-lei9725-atual.doc/view"


def test_artigo_com_redacao_antiga_e_nova_devolve_a_nova(settings: Settings) -> None:
    [art] = legislacao.carregar(settings).artigo("Lei 9.725", "31")
    assert not art.revogado
    assert "sujeita o infrator a multa" in art.texto


def test_artigo_so_revogado(settings: Settings) -> None:
    [art] = legislacao.carregar(settings).artigo("Lei 9.725", "20")
    assert art.revogado
    assert art.texto == ""


@pytest.mark.parametrize(("norma", "artigo"), [("Lei 9.725", "999"), ("Constituição", "5"), ("Lei 9.725", "caput")])
def test_artigo_inexistente(settings: Settings, norma: str, artigo: str) -> None:
    assert legislacao.carregar(settings).artigo(norma, artigo) == []


def test_artigos_citados_num_auto(settings: Settings) -> None:
    leg = legislacao.carregar(settings)
    achados = leg.citados("LEI 9725/09 - ART. 31, DECRETO 13842/10, ART. 84 E 85")
    assert [d.titulo for d in achados] == ["Decreto 13.842, Art. 84", "Lei 9.725, Art. 31"]


def test_busca_por_texto_so_em_vigentes(settings: Settings) -> None:
    leg = legislacao.carregar(settings)
    achados = leg.buscar("obra sem alvará de construção")
    assert achados[0].titulo == "Lei 9.725, Art. 18"
    assert all(not d.revogado for d in achados)
    assert [d.rotulo for d in leg.buscar("mesas e cadeiras")] == ["Anexo I, item 96"]
    assert leg.buscar("presidente da república") == []


def test_normas_do_acervo(settings: Settings) -> None:
    assert legislacao.carregar(settings).normas() == ["Decreto 13.842", "Lei 8.616", "Lei 9.725"]


def test_legislacao_indisponivel(settings: Settings, tmp_path: Path) -> None:
    with pytest.raises(legislacao.LegislacaoIndisponivel):
        legislacao.carregar(settings.model_copy(update={"legislacao": tmp_path / "nada.jsonl"}))


# ---------- Resultado e efeito no auto ----------


def test_tabela_cobre_todas_as_categorias_nas_duas_instancias() -> None:
    for instancia in ("1a_instancia", "2a_instancia"):
        assert set(resultados.EFEITO_NO_AUTO[instancia]) == set(resultados.CATEGORIAS)
        assert set(resultados.EFEITO_NO_AUTO[instancia].values()) <= set(resultados.EFEITOS)


@pytest.mark.parametrize(
    ("resultado", "efeito"),
    [
        ("indeferido", "mantido"),
        ("deferido", "cancelado"),
        ("parcialmente deferido", "parcial"),
        ("não conhecido", "mantido sem análise do mérito"),
        ("extinto", "não se aplica"),
        ("diligência", "não se aplica"),
        (None, "não se aplica"),
        ("outra coisa", "não se aplica"),
    ],
)
def test_efeito_no_auto(resultado, efeito: str) -> None:
    assert resultados.efeito_no_auto(resultado, "1a_instancia") == efeito
    assert resultados.efeito_no_auto(resultado, "instância desconhecida") == efeito


def test_categoria() -> None:
    assert resultados.categoria(None) == resultados.SEM_RESULTADO
    assert resultados.categoria("deferido") == "deferido"


# ---------- Contagem de resultados ----------


def test_contagem_por_infracao(settings: Settings) -> None:
    con = conectar(settings.indice)
    r = busca.contar_resultados(con, "obra sem alvará")
    assert r["infracoes"] == [{"infracao": "EXECUTAR OBRA SEM ALVARÁ", "decisoes": 3}]
    assert (r["total"], r["sem_resultado"]) == (3, 1)
    assert r["por_resultado"]["indeferido"] == 1
    assert r["por_resultado"]["deferido"] == 1
    assert r["por_resultado"]["sem resultado"] == 1
    # Todas as categorias aparecem, mesmo com zero.
    assert list(r["por_resultado"]) == list(resultados.CATEGORIAS)
    assert r["por_efeito"] == {
        "mantido": 1,
        "cancelado": 1,
        "parcial": 0,
        "mantido sem análise do mérito": 0,
        "não se aplica": 1,
    }
    assert list(r["por_instancia"]) == ["1a_instancia", "2a_instancia"]
    assert r["por_instancia"]["1a_instancia"]["total"] == 2
    assert r["por_instancia"]["2a_instancia"]["sem_resultado"] == 1


def test_contagem_filtrada_por_instancia(settings: Settings) -> None:
    r = busca.contar_resultados(conectar(settings.indice), "obra sem alvará", "1a_instancia")
    assert r["total"] == 2
    assert list(r["por_instancia"]) == ["1a_instancia"]


def test_contagem_sem_infracao_sugere_parecidas(settings: Settings) -> None:
    con = conectar(settings.indice)
    r = busca.contar_resultados(con, "deixar de construir calçada")
    assert r["total"] == 0
    assert r["infracoes"] == []
    assert r["parecidas"][0] == {"infracao": "DEIXAR DE CONSTRUIR PASSEIO", "decisoes": 2}
    assert busca.contar_resultados(con, "pesca ilegal")["parecidas"] == []
    assert busca.contar_resultados(con, "de a o")["total"] == 0


def test_contagem_agrupa_grafias_e_respeita_sem_e_com(tmp_path: Path) -> None:
    def voto(file_id: str, infracao: str) -> dict:
        auto = {"numero": f"{file_id}AI", "infracao": infracao}
        return {"file_id": file_id, "instancia": "1a_instancia", "texto": "texto", "autos": [auto]}

    indice = tmp_path / "indice.db"
    gerar_indice(
        [
            voto("a", "EXECUTAR OBRA SEM ALVARÁ"),
            voto("b", "EXECUTAR OBRA SEM ALVARá"),
            voto("c", "EXECUTAR OBRA COM ALVARÁ DESRESPEITANDO O PROJETO"),
        ],
        indice,
        resultados={"a": "indeferido", "b": "deferido", "c": "deferido"},
    )
    con = conectar(indice)
    [grupo, *_] = busca.infracoes(con)
    assert grupo.nome == "EXECUTAR OBRA SEM ALVARÁ"
    assert grupo.grafias == ("EXECUTAR OBRA SEM ALVARÁ", "EXECUTAR OBRA SEM ALVARá")
    r = busca.contar_resultados(con, "obra sem alvará")
    assert r["total"] == 2
    assert r["por_efeito"]["mantido"] == r["por_efeito"]["cancelado"] == 1


def test_contagem_respeita_nao(tmp_path: Path) -> None:
    """ "Edificação residencial" não soma "EDIFICAÇÃO NÃO RESIDENCIAL"; com "não" na consulta, só ela."""

    def voto(file_id: str, infracao: str) -> dict:
        auto = {"numero": f"{file_id}AI", "infracao": infracao}
        return {"file_id": file_id, "instancia": "1a_instancia", "texto": "texto", "autos": [auto]}

    indice = tmp_path / "indice.db"
    gerar_indice(
        [
            voto("a", "OCUPAR EDIFICAÇÃO RESIDENCIAL SEM BAIXA DE CONSTRUÇÃO"),
            voto("b", "OCUPAR EDIFICAÇÃO NÃO RESIDENCIAL SEM BAIXA DE CONSTRUÇÃO"),
            voto("c", "OCUPAR EDIFICAÇÃO NÃO RESIDENCIAL SEM BAIXA DE CONSTRUÇÃO"),
            voto("d", "DEIXAR DE LIMPAR TERRENO NÃO EDIFICADO"),
        ],
        indice,
        resultados={"a": "indeferido", "b": "deferido", "c": "deferido", "d": "indeferido"},
    )
    con = conectar(indice)
    residencial = busca.contar_resultados(con, "ocupar edificação residencial sem baixa")
    assert [i["infracao"] for i in residencial["infracoes"]] == [
        "OCUPAR EDIFICAÇÃO RESIDENCIAL SEM BAIXA DE CONSTRUÇÃO"
    ]
    assert residencial["total"] == 1
    nao_residencial = busca.contar_resultados(con, "edificação não residencial sem baixa")
    assert nao_residencial["total"] == 2
    # O "não" de outro termo não atrapalha: a consulta não afirma "edificado".
    assert busca.contar_resultados(con, "limpar terreno")["total"] == 1
    melhor, _ = busca.infracao_mais_proxima(con, "imóvel residencial ocupado sem baixa de construção")
    assert melhor.nome == "OCUPAR EDIFICAÇÃO RESIDENCIAL SEM BAIXA DE CONSTRUÇÃO"


# ---------- BM25 ----------


def test_bm25_melhores() -> None:
    indice = IndiceBm25([termos("alvará de construção"), termos("passeio e calçada"), termos("alvará passeio")])
    assert len(indice) == 3
    assert indice.melhores(termos("alvará"), k=5) == [0, 2]
    assert indice.melhores(termos("alvará construção"), k=5, fracao_minima=0.9) == [0]
    assert indice.melhores(termos("nada"), k=5) == []
    assert IndiceBm25([]).melhores(["alvara"], k=3) == []


def test_termos_podem_manter_palavras_vazias() -> None:
    assert termos("obra sem alvará") == ["obra", "alvara"]
    assert termos("obra sem alvará", vazias=frozenset()) == ["obra", "sem", "alvara"]
