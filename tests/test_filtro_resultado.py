"""Filtro "Resultado" da busca: grupos, regra da etiqueta (nome do arquivo primeiro) e a API."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.db import conectar
from api.indice import gerar_indice
from api.services import busca, resultados

APP_JS = Path(__file__).resolve().parents[1] / "site_publico" / "app.js"


def _voto(file_id: str, nome: str) -> dict:
    return {"file_id": file_id, "nome_arquivo": nome, "instancia": "1a_instancia", "texto": "texto", "autos": []}


@pytest.mark.parametrize(
    ("nome", "lido", "esperado"),
    [
        ("VOTO INDEFERIDO.pdf", None, "indeferido"),
        ("Voto - NÃO CONHECIDO.docx", "deferido", "não conhecido"),  # o nome prevalece, como na etiqueta
        ("voto deferido.pdf", "indeferido", "deferido"),
        ("voto.pdf", "parcialmente deferido", "parcialmente deferido"),
        ("voto_indeferido.pdf", "diligência", "diligência"),  # "_" é letra para o \b, como no JavaScript
        ("voto.pdf", None, None),
    ],
)
def test_resultado_exibido_segue_a_etiqueta(nome: str, lido: str | None, esperado: str | None) -> None:
    assert resultados.resultado_exibido(nome, lido) == esperado


def test_grupos_juntam_parcial_com_deferido_e_extinto_com_nao_conhecido() -> None:
    assert resultados.grupo("parcialmente deferido") == resultados.grupo("deferido") == "deferido"
    assert resultados.grupo("extinto") == resultados.grupo("não conhecido") == "nao_conhecido"
    assert resultados.grupo("diligência") == "diligencia"
    assert resultados.grupo(None) is None
    # Toda categoria lida (menos "sem resultado") cai em exatamente um grupo.
    lidas = [c for c in resultados.CATEGORIAS if c != resultados.SEM_RESULTADO]
    assert sorted(m for membros in resultados.GRUPOS.values() for m in membros) == sorted(lidas)


def test_regra_do_nome_e_grupos_iguais_aos_do_site() -> None:
    """app.js filtra e mostra a etiqueta no navegador: as regras dele e as daqui não podem divergir."""
    js = APP_JS.read_text(encoding="utf-8")
    bloco_nome = js[js.index("const RESULTADOS_NO_NOME") : js.index("];", js.index("const RESULTADOS_NO_NOME"))]
    do_js = [(p, r.lower()) for p, r in re.findall(r'\[/(.+?)/, "([^"]+)"\]', bloco_nome)]
    do_py = [(p.pattern, r) for p, r in resultados._NO_NOME]
    assert do_js == do_py

    bloco_grupos = js[js.index("const GRUPO_DO_RESULTADO") : js.index("};", js.index("const GRUPO_DO_RESULTADO"))]
    grupos_js = dict(re.findall(r'^\s*"?([^":\n]+?)"?: "(\w+)",?$', bloco_grupos.split("{", 1)[1], re.M))
    grupos_py = {membro: nome for nome, membros in resultados.GRUPOS.items() for membro in membros}
    assert grupos_js == grupos_py


def test_busca_filtra_pelo_grupo(tmp_path: Path) -> None:
    indice = tmp_path / "indice.db"
    gerar_indice(
        [
            _voto("def", "voto.pdf"),
            _voto("parcial", "voto.pdf"),
            _voto("indef_pelo_nome", "VOTO INDEFERIDO.pdf"),
            _voto("nc", "voto.pdf"),
            _voto("extinto", "voto.pdf"),
            _voto("dilig", "voto.pdf"),
            _voto("sem", "voto.pdf"),
        ],
        indice,
        resultados={
            "def": "deferido",
            "parcial": "parcialmente deferido",
            "indef_pelo_nome": "deferido",  # o nome diz indeferido: vale o nome
            "nc": "não conhecido",
            "extinto": "extinto",
            "dilig": "diligência",
        },
    )
    con = conectar(indice)

    def achados(resultado: str, q: str = "") -> set[str]:
        r = busca.buscar(con, busca.ParametrosBusca(q=q, resultado=resultado, limit=50))
        assert r["total"] == len(r["items"])
        return {item["file_id"] for item in r["items"]}

    assert achados("deferido") == {"def", "parcial"}
    assert achados("indeferido") == {"indef_pelo_nome"}
    assert achados("nao_conhecido") == {"nc", "extinto"}
    assert achados("diligencia") == {"dilig"}
    assert len(achados("todos")) == 7
    assert achados("deferido", q="texto") == {"def", "parcial"}  # também com consulta (FTS)


def test_api_filtro_de_resultado(client: TestClient) -> None:
    # No índice de exemplo, voto1 foi lido como indeferido e voto2 como deferido.
    def ids(params: dict) -> set[str]:
        return {item["file_id"] for item in client.get("/api/search", params=params).json()["items"]}

    assert ids({"q": "obra sem alvará", "resultado": "indeferido"}) == {"voto1"}
    assert ids({"q": "obra sem alvará", "resultado": "deferido"}) == {"voto2"}
    assert ids({"resultado": "deferido", "instancia": "2a_instancia"}) == set()
    assert client.get("/api/search", params={"resultado": "parcial"}).status_code == 422
