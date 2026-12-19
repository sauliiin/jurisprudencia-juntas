"""O que a infraestrutura precisa garantir para /api/agente funcionar na AWS (sem chamar a AWS)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from api.config import Settings

RAIZ = Path(__file__).resolve().parent.parent


class _Carregador(yaml.SafeLoader):
    """Lê o template ignorando as tags do CloudFormation (!Ref, !Sub, !GetAtt...)."""


_Carregador.add_multi_constructor("!", lambda carregador, sufixo, no: None)


@pytest.fixture(scope="module")
def template() -> dict:
    return yaml.load((RAIZ / "infra/aws/template.yaml").read_text(encoding="utf-8"), Loader=_Carregador)


def test_lambda_espera_mais_que_o_agente(template: dict) -> None:
    funcao = template["Resources"]["ApiFunction"]["Properties"]
    variaveis = funcao["Environment"]["Variables"]
    tempo = float(variaveis["JURIS_AGENTE_TEMPO"])
    assert tempo == Settings.model_fields["agente_tempo"].default
    # Folga para a última resposta do modelo; o API Gateway corta em 30 s.
    assert tempo + 4 <= funcao["Timeout"] < 30
    assert variaveis["JURIS_LEGISLACAO"] == "/var/task/legislacao.jsonl"


def test_rota_post_com_limite_proprio(template: dict) -> None:
    eventos = template["Resources"]["ApiFunction"]["Properties"]["Events"]
    assert eventos["Agente"]["Properties"] == {"ApiId": None, "Path": "/api/agente", "Method": "POST"}
    limites = template["Resources"]["HttpApi"]["Properties"]["RouteSettings"]["POST /api/agente"]
    assert limites["ThrottlingRateLimit"] <= 1


def test_cloudfront_deixa_o_post_chegar(template: dict) -> None:
    distribuicao = next(r for r in template["Resources"].values() if r["Type"] == "AWS::CloudFront::Distribution")
    comportamentos = distribuicao["Properties"]["DistributionConfig"]["CacheBehaviors"]
    caminhos = [c["PathPattern"] for c in comportamentos]
    # O primeiro que casa vale: /api/agente tem de vir antes de /api/*.
    assert caminhos.index("/api/agente") < caminhos.index("/api/*")
    agente = comportamentos[caminhos.index("/api/agente")]
    assert "POST" in agente["AllowedMethods"]
    assert agente["CachePolicyId"] == "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"  # CachingDisabled
    assert "POST" not in comportamentos[caminhos.index("/api/*")]["AllowedMethods"]


def test_pacote_do_lambda_leva_a_legislacao() -> None:
    script = (RAIZ / "infra/aws/build_lambda.sh").read_text(encoding="utf-8")
    assert "cp site_data/legislacao.jsonl build/lambda/" in script
    assert "cp site_data/entendimento.json build/lambda/" in script


# ---------- Relator (/api/relator/*) ----------


def test_relator_tem_funcao_propria_sem_o_indice(template: dict) -> None:
    funcao = template["Resources"]["RelatorFunction"]["Properties"]
    variaveis = funcao["Environment"]["Variables"]
    assert funcao["CodeUri"] == "../../build/lambda_relator/"
    assert funcao["Handler"] == "api.lambda_relator.handler"
    assert "JURIS_INDICE" not in variaveis
    # CORS só para o site do relator no GitHub Pages
    assert variaveis["JURIS_CORS_ORIGINS"] == "https://sauliiin.github.io"
    tempo = float(variaveis["JURIS_RELATOR_TEMPO"])
    assert tempo == Settings.model_fields["relator_tempo"].default
    assert tempo + 4 <= funcao["Timeout"] < 30


def test_rotas_do_relator_com_ia_tem_limite_proprio(template: dict) -> None:
    eventos = template["Resources"]["RelatorFunction"]["Properties"]["Events"]
    caminhos = {(e["Properties"]["Method"], e["Properties"]["Path"]) for e in eventos.values()}
    assert ("OPTIONS", "/api/relator/{proxy+}") in caminhos
    limites = template["Resources"]["HttpApi"]["Properties"]["RouteSettings"]
    # A busca no SIF faz um login na PBH por pedido: limite igual ao das rotas com IA.
    for rota in ("POST /api/relator/anonimizar", "POST /api/relator/resumo", "POST /api/relator/sif/autos"):
        assert (rota.split()[0], rota.split()[1]) in caminhos
        assert limites[rota]["ThrottlingRateLimit"] <= 1


def test_cloudfront_deixa_o_post_do_relator_chegar(template: dict) -> None:
    comportamentos = template["Resources"]["Distribution"]["Properties"]["DistributionConfig"]["CacheBehaviors"]
    caminhos = [c["PathPattern"] for c in comportamentos]
    assert caminhos.index("/api/relator/*") < caminhos.index("/api/*")
    relator = comportamentos[caminhos.index("/api/relator/*")]
    assert {"POST", "OPTIONS"} <= set(relator["AllowedMethods"])


def test_pacote_do_relator_leva_o_autos_pbh() -> None:
    script = (RAIZ / "infra/aws/build_lambda.sh").read_text(encoding="utf-8")
    assert "requirements-lambda-relator.txt" in script
    assert "grep '^autos-pbh @' requirements-relator.txt" in script
    dependencias = (RAIZ / "infra/aws/requirements-lambda-relator.txt").read_text(encoding="utf-8")
    assert "pdfplumber" in dependencias
    # A mesma versão do curl_cffi nos testes e no Lambda.
    curl = next(linha for linha in dependencias.splitlines() if linha.startswith("curl_cffi=="))
    assert curl in (RAIZ / "requirements-relator.txt").read_text(encoding="utf-8")


def test_merito_do_relator_fica_na_funcao_do_indice(template: dict) -> None:
    eventos = template["Resources"]["ApiFunction"]["Properties"]["Events"]
    caminhos = {(e["Properties"]["Method"], e["Properties"]["Path"]) for e in eventos.values()}
    # Precedentes (GET) pela rota geral; a fundamentação (POST, com IA) com rota e limite próprios.
    assert ("GET", "/api/{proxy+}") in caminhos
    assert ("POST", "/api/relator/fundamentos") in caminhos
    limites = template["Resources"]["HttpApi"]["Properties"]["RouteSettings"]
    assert limites["POST /api/relator/fundamentos"]["ThrottlingRateLimit"] <= 1


def test_busca_liberada_para_o_site_do_relator(template: dict) -> None:
    variaveis = template["Resources"]["ApiFunction"]["Properties"]["Environment"]["Variables"]
    assert variaveis["JURIS_CORS_ORIGINS"] == "https://sauliiin.github.io"
