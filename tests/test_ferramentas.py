"""Ferramentas do agente: schema tirado das assinaturas, validação, fontes numeradas e erros."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from api.agente import ferramentas
from api.agente.ferramentas import Ferramentas, Fontes, argumentos_para_log, definicoes
from api.config import Settings
from api.services import legislacao, pergunta


@pytest.fixture(autouse=True)
def _limpa_caches():
    legislacao._carregar.cache_clear()
    pergunta._carregar.cache_clear()
    yield
    legislacao._carregar.cache_clear()
    pergunta._carregar.cache_clear()


@pytest.fixture
def f(settings: Settings) -> Ferramentas:
    return Ferramentas(settings)


# ---------- Schema ----------


def _chaves(schema) -> set[str]:
    if isinstance(schema, dict):
        return set(schema) | {c for v in schema.values() for c in _chaves(v)}
    if isinstance(schema, list):
        return {c for v in schema for c in _chaves(v)}
    return set()


def test_definicoes_no_formato_da_openai() -> None:
    defs = definicoes()
    assert [d["function"]["name"] for d in defs] == list(ferramentas.NOMES)
    assert all(d["type"] == "function" and d["function"]["description"] for d in defs)
    assert "title" not in _chaves(defs)
    decisoes = defs[0]["function"]["parameters"]
    assert decisoes["required"] == ["consulta"]
    assert decisoes["properties"]["instancia"]["enum"] == ["todas", "1a_instancia", "2a_instancia"]
    assert (decisoes["properties"]["limite"]["maximum"], decisoes["properties"]["limite"]["default"]) == (3, 3)
    # A descrição é a docstring do método, numa linha.
    assert "\n" not in defs[1]["function"]["description"]
    json.dumps(defs)  # serializável


# ---------- buscar_decisoes ----------


def test_buscar_decisoes(f: Ferramentas) -> None:
    obs = f.executar("buscar_decisoes", {"consulta": "obra sem alvará"})
    assert obs.erro is None
    assert obs.dados["total"] == 3
    assert obs.resultados == len(obs.dados["decisoes"]) == 3
    primeira = obs.dados["decisoes"][0]
    assert primeira["n"] == 1
    assert {"resultado", "efeito_no_auto", "infracoes", "dispositivos", "trecho"} <= set(primeira)
    assert "<mark>" not in primeira["trecho"]
    fonte = next(iter(f.fontes))
    assert fonte.tipo == "decisao"
    assert fonte.link.startswith("/site_publico/?voto=")


def test_resultado_e_efeito_da_decisao(f: Ferramentas) -> None:
    decisoes = f.executar("buscar_decisoes", {"consulta": "obra sem alvará", "instancia": "1a_instancia"}).dados
    por_resultado = {d["resultado"]: d["efeito_no_auto"] for d in decisoes["decisoes"]}
    assert por_resultado == {"indeferido": "mantido", "deferido": "cancelado"}
    assert decisoes["decisoes"][0]["infracoes"] == ["EXECUTAR OBRA SEM ALVARÁ"]
    assert decisoes["decisoes"][0]["dispositivos"] == ["LEI 9725/09 - ART. 12"]


def test_mesma_fonte_mantem_o_numero(f: Ferramentas) -> None:
    a = f.executar("buscar_decisoes", {"consulta": "obra sem alvará"}).dados["decisoes"]
    b = f.executar("buscar_decisoes", {"consulta": "alvará", "instancia": "1a_instancia"}).dados["decisoes"]
    assert {d["n"] for d in b} <= {d["n"] for d in a}
    assert len(f.fontes) == 3


def test_buscar_decisoes_sem_resultado(f: Ferramentas) -> None:
    obs = f.executar("buscar_decisoes", {"consulta": "pesca ilegal"})
    assert obs.dados == {"consulta": "pesca ilegal", "total": 0, "decisoes": []}
    assert obs.resultados == 0


# ---------- buscar_entendimento ----------


def test_buscar_entendimento(f: Ferramentas) -> None:
    obs = f.executar("buscar_entendimento", {"consulta": "lote penhorado precisa ser roçado?"})
    [topico] = obs.dados["topicos"]
    assert topico["titulo"].endswith("1.4 - Autuação para roçar lote penhorado")
    [fonte] = list(f.fontes)
    assert (fonte.tipo, fonte.link) == ("entendimento", "https://drive.google.com/file/d/ent/view")
    assert f.executar("buscar_entendimento", {"consulta": "presidente da república"}).dados["topicos"] == []


# ---------- buscar_legislacao ----------


def test_legislacao_por_norma_e_artigo(f: Ferramentas) -> None:
    obs = f.executar("buscar_legislacao", {"norma": "Lei nº 9.725/09", "artigo": "18"})
    [art] = obs.dados["artigos"]
    assert (art["norma"], art["dispositivo"], art["revogado"]) == ("Lei 9.725", "Art. 18", False)
    assert "aviso" not in obs.dados


def test_legislacao_norma_dentro_da_consulta(f: Ferramentas) -> None:
    [art] = f.executar("buscar_legislacao", {"consulta": "Lei 9.725", "artigo": "art. 31"}).dados["artigos"]
    assert art["dispositivo"] == "Art. 31"


def test_legislacao_artigo_inexistente_avisa(f: Ferramentas) -> None:
    obs = f.executar("buscar_legislacao", {"norma": "Lei 9.725", "artigo": "999"})
    assert obs.dados["artigos"] == []
    assert "não está no acervo" in obs.dados["aviso"]
    assert "Lei 8.616" in obs.dados["aviso"]
    assert len(f.fontes) == 0


def test_legislacao_artigo_sem_norma_e_erro(f: Ferramentas) -> None:
    assert "Informe a norma" in f.executar("buscar_legislacao", {"artigo": "5"}).erro
    assert "Informe a consulta" in f.executar("buscar_legislacao", {}).erro


def test_legislacao_artigo_revogado(f: Ferramentas) -> None:
    [art] = f.executar("buscar_legislacao", {"norma": "Lei 9.725", "artigo": "20"}).dados["artigos"]
    assert art["revogado"] is True
    assert art["texto"] == "(revogado)"


def test_legislacao_pela_citacao_do_auto(f: Ferramentas) -> None:
    obs = f.executar("buscar_legislacao", {"consulta": "LEI 9725/09 - ART. 31, DECRETO 13842/10, ART. 84"})
    assert [a["dispositivo"] for a in obs.dados["artigos"]] == ["Art. 84", "Art. 31"]
    vazio = f.executar("buscar_legislacao", {"consulta": "LEI 9725/09 - ART. 77"})
    assert "Nenhum dos artigos citados" in vazio.dados["aviso"]


def test_legislacao_por_tema(f: Ferramentas) -> None:
    obs = f.executar("buscar_legislacao", {"consulta": "alvará de construção"})
    assert obs.dados["artigos"][0]["dispositivo"] == "Art. 18"
    so_8616 = f.executar("buscar_legislacao", {"consulta": "passeio construído", "norma": "Lei 8.616"})
    assert [a["norma"] for a in so_8616.dados["artigos"]] == ["Lei 8.616"]
    nada = f.executar("buscar_legislacao", {"consulta": "presidente da república"})
    assert nada.dados["aviso"] == "Nenhum artigo vigente do acervo trata destes termos."


# ---------- contar_resultados ----------


def test_contar_resultados(f: Ferramentas) -> None:
    obs = f.executar("contar_resultados", {"infracao": "obra sem alvará"})
    d = obs.dados
    assert (d["total"], d["sem_resultado"], d["n"]) == (3, 1, 1)
    assert d["por_resultado"] == {"indeferido": 1, "deferido": 1, "sem resultado": 1}
    assert d["por_instancia"]["2a_instancia"] == {"total": 1, "sem_resultado": 1, "sem resultado": 1}
    [fonte] = list(f.fontes)
    assert fonte.tipo == "contagem"
    assert fonte.texto.startswith("3 decisões (1ª instância: 2; 2ª instância: 1), 1 sem resultado lido.")
    # A contagem completa (todas as categorias) fica para a resposta estruturada, uma vez só.
    f.executar("contar_resultados", {"infracao": "OBRA SEM ALVARÁ"})
    assert len(f.contagens) == 1
    assert list(f.contagens[0]["por_resultado"])[-1] == "sem resultado"


def test_contar_resultados_por_instancia(f: Ferramentas) -> None:
    obs = f.executar("contar_resultados", {"infracao": "obra sem alvará", "instancia": "2a_instancia"})
    assert obs.dados["total"] == 1
    assert next(iter(f.fontes)).titulo.endswith("(2ª instância)")


def test_contar_resultados_sem_infracao(f: Ferramentas) -> None:
    parecida = f.executar("contar_resultados", {"infracao": "deixar de construir calçada"}).dados
    assert parecida["parecidas"] == ["DEIXAR DE CONSTRUIR PASSEIO"]
    assert "tente uma das parecidas" in parecida["aviso"]
    nada = f.executar("contar_resultados", {"infracao": "pesca ilegal"})
    assert nada.dados["aviso"] == "Nenhuma decisão do acervo tem infração com esses termos."
    assert nada.resultados == 0
    assert len(f.fontes) == 0


# ---------- Erros e log ----------


def test_argumentos_invalidos(f: Ferramentas) -> None:
    obs = f.executar("buscar_decisoes", {"consulta": "x", "limite": 50})
    assert obs.erro.startswith("Argumentos inválidos (consulta:")
    assert "limite" in obs.erro
    assert "infracao: Field required" in f.executar("contar_resultados", {}).erro


def test_argumentos_extras_sao_ignorados(f: Ferramentas) -> None:
    assert f.executar("buscar_entendimento", {"consulta": "dupla visita", "pagina": 2}).erro is None


def test_ferramenta_desconhecida(f: Ferramentas) -> None:
    assert f.executar("apagar_tudo", {}).erro.startswith("Ferramenta desconhecida: apagar_tudo.")


def test_acervo_indisponivel(settings: Settings, tmp_path: Path, caplog) -> None:
    sem_nada = settings.model_copy(update={"indice": tmp_path / "x.db", "dados_dir": tmp_path})
    f = Ferramentas(sem_nada)
    with caplog.at_level(logging.ERROR, logger="api"):
        for nome, args in [
            ("buscar_decisoes", {"consulta": "obra"}),
            ("buscar_entendimento", {"consulta": "obra"}),
            ("buscar_legislacao", {"consulta": "obra"}),
            ("contar_resultados", {"infracao": "obra"}),
        ]:
            assert f.executar(nome, args).erro == "Esta parte do acervo está indisponível agora."
    assert [r.msg for r in caplog.records].count("ferramenta_sem_acervo") == 4


def test_consulta_fts_invalida(f: Ferramentas, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("api.services.busca.fts_query", lambda *_: "AND AND")
    assert f.executar("buscar_decisoes", {"consulta": "obra"}).erro.startswith("Consulta inválida")


def test_log_sem_texto_livre(f: Ferramentas, caplog) -> None:
    with caplog.at_level(logging.INFO, logger="api"):
        f.executar("buscar_decisoes", {"consulta": "obra sem alvará", "instancia": "1a_instancia"})
    [registro] = [r for r in caplog.records if r.msg == "agente_ferramenta"]
    assert registro.ferramenta == "buscar_decisoes"
    assert registro.argumentos == {"consulta_caracteres": 15, "instancia": "1a_instancia"}
    assert registro.resultados == 2
    assert "obra sem alvará" not in json.dumps(vars(registro), default=str, ensure_ascii=False)


def test_argumentos_para_log() -> None:
    assert argumentos_para_log({"infracao": "abc", "norma": "Lei 9.725", "artigo": "18"}) == {
        "infracao_caracteres": 3,
        "norma": "Lei 9.725",
        "artigo": "18",
    }


def test_fontes_numeradas_na_ordem() -> None:
    fontes = Fontes()
    assert fontes.registrar("decisao", "a", "A", "texto") == 1
    assert fontes.registrar("legislacao", "a", "A", "texto") == 2  # outro tipo, outra fonte
    assert fontes.registrar("decisao", "a", "A", "texto") == 1
    assert [x.n for x in fontes] == [1, 2]
