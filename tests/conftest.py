"""Fixtures: índice SQLite pequeno com decisões fictícias e a API apontando para ele."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.config import Settings
from api.indice import gerar_indice
from api.main import create_app


def _voto(file_id: str, instancia: str, texto: str, autos: list[dict], **extra) -> dict:
    numero = "1ª" if instancia == "1a_instancia" else "2ª"
    return {
        "file_id": file_id,
        "nome_arquivo": f"{file_id} - [AUTUADO].pdf",
        "instancia": instancia,
        "decisao_instancia": f"Decisão de {numero} instância",
        "protocolo": f"31.0000{file_id[-1]}/2025-00",
        "assunto": f"Cancelamento do auto {autos[0]['numero']}" if autos else "",
        "texto": texto,
        "autos": autos,
        **extra,
    }


def _auto(numero: str, infracao: str, lei: str = "LEI 9725/09") -> dict:
    return {
        "numero": numero,
        "infracao": infracao,
        "dispositivo_legal_transgredido": f"{lei} - ART. 12",
        "local_constatacao": "RUA FICTÍCIA, Nº 1 - CENTRO",
        "lei": lei,
        "pdf_encontrado": True,
    }


VOTOS = [
    _voto(
        "voto1",
        "1a_instancia",
        "O recorrente executou obra sem alvará de construção. DISPOSITIVO DA DECISÃO: indefiro. "
        "Belo Horizonte, 10 de março de 2025.",
        [_auto("20250000001AI", "EXECUTAR OBRA SEM ALVARÁ")],
        drive_file_id_publico="drivePublico1",
    ),
    _voto(
        "voto2",
        "1a_instancia",
        "Obra sem alvará regularizada no prazo. Defiro o pedido. Belo Horizonte, 5 de abril de 2025.",
        [_auto("20250000002AI", "EXECUTAR OBRA SEM ALVARÁ")],
    ),
    _voto(
        "voto3",
        "2a_instancia",
        "Passeio irregular em frente ao imóvel; o alvará não se aplica. 20 de março de 2025.",
        [_auto("20250000003AN", "DEIXAR DE CONSTRUIR PASSEIO", "LEI 8616/03")],
    ),
    _voto(
        "voto4",
        "2a_instancia",
        "Pedido de prazo para regularização do passeio. 2 de fevereiro de 2024.",
        [_auto("20240000004AN", "DEIXAR DE CONSTRUIR PASSEIO", "LEI 8616/03")],
    ),
    _voto(
        "voto5",
        "1a_instancia",
        "Mesas e cadeiras no logradouro sem licença. 15 de janeiro de 2024.",
        [_auto("20240000005AI", "UTILIZAR MESA E CADEIRA SEM LICENÇA", "LEI 8616/03")],
    ),
    _voto(
        "voto6",
        "1a_instancia",
        "Engenho de publicidade sem licença. Sem data por extenso.",
        [],
    ),
    _voto(
        "voto7",
        "2a_instancia",
        "Recurso sobre obra sem alvará na segunda instância. 30 de março de 2025.",
        # Um JSONL antigo ainda com o autuado: o índice público tem de descartá-lo.
        [{**_auto("20250000007AI", "EXECUTAR OBRA SEM ALVARÁ"), "autuado": "FULANO DE TAL"}],
    ),
]


def _norma(categoria: str, arquivo: str, unidades: list[tuple]) -> dict:
    """Uma norma do legislacao.jsonl: (tipo, numero, rotulo, texto, revogado, trecho riscado ou "")."""
    texto, dispositivos, riscado, vistos = "", [], [], {}
    for tipo, numero, rotulo, corpo, revogado, risco in unidades:
        inicio = len(texto)
        texto += corpo + "\n\n"
        if risco:
            riscado.append([len(texto), len(texto) + len(risco)])
            texto += risco + "\n\n"
        base = f"{'art' if tipo == 'artigo' else tipo}-{numero}" + ("-revogado" if revogado else "")
        vistos[base] = vistos.get(base, 0) + 1
        dispositivos.append(
            {
                "tipo": tipo,
                "numero": numero,
                "rotulo": rotulo,
                "inicio": inicio,
                "fim": len(texto),
                "revogado": revogado,
                "id": base if vistos[base] == 1 else f"{base}-{vistos[base]}",
                "contexto": "CAPÍTULO I – DISPOSIÇÕES GERAIS" if tipo != "preambulo" else "",
            }
        )
    return {
        "file_id": f"leg-{arquivo}",
        "nome_arquivo": arquivo,
        "categoria": categoria,
        "texto": texto,
        "riscado": riscado,
        "dispositivos": dispositivos,
        "drive_view_url": f"https://drive.google.com/file/d/leg-{arquivo}/view",
    }


LEGISLACAO = [
    _norma(
        "Lei 9.725",
        "lei9725-atual.doc",
        [
            ("preambulo", "", "Ementa e preâmbulo", "LEI Nº 9.725, DE 2009. Código de Edificações.", False, ""),
            (
                "artigo",
                "18",
                "Art. 18",
                "Art. 18 - Nenhuma obra poderá ser iniciada sem a emissão do Alvará de Construção.",
                False,
                "Redação antiga: a obra podia começar com o protocolo do pedido.",
            ),
            ("artigo", "20", "Art. 20", "Art. 20 - Revogado pela Lei nº 11.181.", True, ""),
            ("artigo", "31", "Art. 31", "Art. 31 - Multa antiga para obra sem alvará.", True, ""),
            ("artigo", "31", "Art. 31", "Art. 31 - Obra sem alvará sujeita o infrator a multa.", False, ""),
        ],
    ),
    _norma(
        "Decreto 13.842",
        "dec13842-atual.doc",
        [("artigo", "84", "Art. 84", "Art. 84 - A baixa de construção depende de vistoria da obra.", False, "")],
    ),
    _norma(
        "Lei 8.616",
        "lei8616-atual.doc",
        [
            (
                "artigo",
                "12",
                "Art. 12",
                "Art. 12 - O passeio deve ser construído e conservado pelo proprietário do imóvel.",
                False,
                "",
            ),
            ("item", "96", "Anexo I, item 96", "96 | Utilizar mesas e cadeiras sem licença | multa", False, ""),
        ],
    ),
]


ENTENDIMENTO = {
    "arquivo": "ENTENDIMENTO JUNTAS 2026.docx",
    "link": "https://drive.google.com/file/d/ent/view",
    "modificado_em": "2026-11-01T10:00:00Z",
    "topicos": [
        {
            "titulo": "CAPÍTULO IV – OBRAS › 2 - Alvará de construção. › 2.2 - Auto emitido durante o bate-estaca",
            "texto": "A fase de fundação já é obra: correta a autuação por obra sem alvará de construção.",
        },
        {
            "titulo": "CAPÍTULO VI – TEMAS DE DIREITO › 1 - Dupla visita.",
            "texto": "A dupla visita exige notificação antes do auto de infração.",
        },
        {
            "titulo": "CAPÍTULO III – LIMPEZA URBANA › 1.4 - Autuação para roçar lote penhorado",
            "texto": "A penhora não retira do proprietário o dever de roçar o lote.",
        },
    ],
}


@pytest.fixture(scope="session")
def pasta_dados(tmp_path_factory: pytest.TempPathFactory) -> Path:
    raiz = tmp_path_factory.mktemp("acervo")
    resultados = {"voto1": "indeferido", "voto2": "deferido"}
    gerar_indice(
        [dict(v, autos=[dict(a) for a in v["autos"]]) for v in VOTOS],
        raiz / "indice_publico.db",
        resultados=resultados,
        arquivos={"voto1": "1a_instancia/voto1.pdf", "voto2": "../fora.pdf"},
        pulados=3,
        origem="teste",
    )
    arquivos = raiz / "arquivos" / "1a_instancia"
    arquivos.mkdir(parents=True)
    (arquivos / "voto1.pdf").write_bytes(b"%PDF-1.4 teste")
    (raiz / "fora.pdf").write_bytes(b"fora da pasta")
    site = raiz / "site"
    site.mkdir()
    (site / "index.html").write_text("<!doctype html><title>site</title>", encoding="utf-8")
    dados = raiz / "dados"
    dados.mkdir()
    (dados / "votos.jsonl").write_text("{}\n", encoding="utf-8")
    (dados / "entendimento.json").write_text(json.dumps(ENTENDIMENTO, ensure_ascii=False), encoding="utf-8")
    (dados / "legislacao.jsonl").write_text(
        "".join(json.dumps(norma, ensure_ascii=False) + "\n" for norma in LEGISLACAO), encoding="utf-8"
    )
    return raiz


@pytest.fixture
def settings(pasta_dados: Path) -> Settings:
    return Settings(
        indice=pasta_dados / "indice_publico.db",
        site_dir=pasta_dados / "site",
        dados_dir=pasta_dados / "dados",
        arquivos_dir=pasta_dados / "arquivos",
        max_limit=5,
        cors_origins=["https://juris.omniai.com.br"],
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as cliente:
        yield cliente
