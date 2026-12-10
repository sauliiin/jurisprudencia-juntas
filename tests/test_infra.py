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
