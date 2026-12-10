"""As quatro ferramentas do agente: só leitura, sobre os mesmos serviços da API.

Cada ferramenta é um método tipado de `Ferramentas`, e a assinatura (tipos, limites e
descrições) é a única definição. Dela saem o schema do tool calling no formato da OpenAI
(`definicoes`), a validação dos argumentos que o modelo manda (`Ferramentas.executar`) e as
ferramentas do servidor MCP (mcp_server/). Nada aqui escreve: o índice abre só para leitura.

Tudo o que uma ferramenta devolve e pode ser citado entra no registro de fontes com um número
[n]. A resposta final só pode citar esses números: o loop (api/agente/loop.py) confere.
"""

from __future__ import annotations

import inspect
import logging
import re
import time
import typing
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass, field
from functools import cache
from typing import Annotated, Any, Final, Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model

from api.citacoes import citacoes, norma_citada
from api.config import Settings
from api.db import IndiceIndisponivel, conectar
from api.schemas import Instancia
from api.services import busca, legislacao, pergunta, resultados
from api.services.busca import ConsultaInvalida
from api.services.legislacao import LegislacaoIndisponivel
from api.services.pergunta import EntendimentoIndisponivel

log = logging.getLogger("api")

TipoFonte = Literal["decisao", "entendimento", "legislacao", "contagem"]

NOMES: Final = ("buscar_decisoes", "buscar_entendimento", "buscar_legislacao", "contar_resultados")

# Quanto de cada fonte vai para o modelo; a resposta da API leva o texto inteiro.
CHARS_TRECHO: Final = 450
CHARS_TOPICO: Final = 1500
CHARS_ARTIGO: Final = 1200
MAX_INFRACOES_OBSERVACAO: Final = 5

# Argumentos em texto livre vão para o log só como tamanho: podem trazer dados pessoais.
TEXTO_LIVRE: Final = frozenset({"consulta", "infracao"})


class ArgumentoInvalido(ValueError):
    """A combinação de argumentos não permite consultar (ex.: artigo sem a norma)."""


@dataclass(frozen=True)
class Fonte:
    n: int
    tipo: TipoFonte
    id: str
    titulo: str
    texto: str
    link: str | None = None


class Fontes:
    """Registro das fontes de uma tarefa: cada item novo ganha o próximo número [n]."""

    def __init__(self) -> None:
        self._itens: list[Fonte] = []
        self._por_chave: dict[tuple[str, str], Fonte] = {}

    def registrar(self, tipo: TipoFonte, id: str, titulo: str, texto: str, link: str | None = None) -> int:
        """Número da fonte; a mesma fonte vista de novo mantém o número que já tinha."""
        chave = (tipo, id)
        if chave not in self._por_chave:
            fonte = Fonte(len(self._itens) + 1, tipo, id, titulo, texto, link)
            self._itens.append(fonte)
            self._por_chave[chave] = fonte
        return self._por_chave[chave].n

    def __len__(self) -> int:
        return len(self._itens)

    def __iter__(self) -> Iterator[Fonte]:
        return iter(self._itens)


@dataclass
class Observacao:
    """O que uma chamada de ferramenta devolveu, para o modelo e para o rastro."""

    ferramenta: str
    argumentos: dict[str, Any]
    dados: dict[str, Any] = field(default_factory=dict)
    resultados: int = 0
    erro: str | None = None
    duracao_ms: float = 0.0

    def para_o_modelo(self) -> dict[str, Any]:
        return {"erro": self.erro} if self.erro else self.dados


_MARCA = re.compile(r"</?mark>")


def _sem_marcas(texto: str) -> str:
    return re.sub(r"\s+", " ", _MARCA.sub("", texto or "")).strip()


def _nao_zero(contagem: dict[str, int]) -> dict[str, int]:
    return {k: v for k, v in contagem.items() if v}


def resumo_contagem(r: dict[str, Any]) -> str:
    """A contagem em uma frase, escrita pelo código (o modelo só a cita)."""
    instancias = "; ".join(
        f"{inst[0]}ª instância: {c['total']}" for inst, c in r["por_instancia"].items() if c["total"]
    )
    por_resultado = ", ".join(f"{k} {v}" for k, v in _nao_zero(r["por_resultado"]).items())
    por_efeito = ", ".join(f"{k} {v}" for k, v in _nao_zero(r["por_efeito"]).items())
    return (
        f"{r['total']} decisões ({instancias}), {r['sem_resultado']} sem resultado lido. "
        f"Resultado: {por_resultado}. Efeito no auto: {por_efeito}."
    )


class Ferramentas:
    """As ferramentas de leitura do acervo, com o registro de fontes de uma tarefa."""

    def __init__(self, settings: Settings, fontes: Fontes | None = None) -> None:
        self.settings = settings
        self.fontes = fontes if fontes is not None else Fontes()
        self.contagens: list[dict[str, Any]] = []

    # ---------- As ferramentas ----------

    def buscar_decisoes(
        self,
        consulta: Annotated[
            str,
            Field(
                min_length=2,
                max_length=300,
                description='Palavras-chave, todas obrigatórias, sem acento ou plural: "obra sem alvará", "passeio".',
            ),
        ],
        instancia: Annotated[Instancia, Field(description="Instância da decisão.")] = "todas",
        ano: Annotated[str, Field(pattern=r"^(\d{4})?$", description="Ano da decisão (AAAA); vazio: todos.")] = "",
        limite: Annotated[int, Field(ge=1, le=8, description="Quantas decisões devolver.")] = 5,
    ) -> dict[str, Any]:
        """Busca decisões das Juntas (1ª e 2ª instância) pelo texto. Devolve as mais relevantes, cada uma com
        resultado, efeito no auto, infrações e dispositivos legais dos autos e um trecho, mais o total de
        decisões encontradas. Use poucas palavras; sem resultado, tente menos ou outras palavras."""
        with closing(conectar(self.settings.indice)) as con:
            achado = busca.buscar(
                con, busca.ParametrosBusca(q=consulta, instancia=instancia, modo="words", ano=ano, limit=limite)
            )
        itens = []
        for item in achado["items"]:
            autos = item["autos"]
            titulo = f"{item['decisao_instancia']}, protocolo {item['protocolo'] or 'sem número'}"
            if item["data"]:
                titulo += f", de {item['data']}"
            trecho = _sem_marcas(item["trecho"])
            n = self.fontes.registrar(
                "decisao", item["file_id"], titulo, trecho, link=f"/site_publico/?voto={quote(item['file_id'])}"
            )
            itens.append(
                {
                    "n": n,
                    "decisao": titulo,
                    "resultado": resultados.categoria(item["resultado"]),
                    "efeito_no_auto": resultados.efeito_no_auto(item["resultado"], item["instancia"]),
                    "infracoes": sorted({a["infracao"].upper() for a in autos if a.get("infracao")}),
                    "dispositivos": sorted(
                        {a["dispositivo_legal_transgredido"] for a in autos if a.get("dispositivo_legal_transgredido")}
                    ),
                    "trecho": trecho[:CHARS_TRECHO],
                }
            )
        return {"consulta": consulta, "total": achado["total"], "decisoes": itens}

    def buscar_entendimento(
        self,
        consulta: Annotated[str, Field(min_length=2, max_length=300, description="Tema ou pergunta, em português.")],
    ) -> dict[str, Any]:
        """Busca no Entendimento das Juntas (Vade Mecum de jurisprudência administrativa, 2026) os tópicos que
        tratam do tema: até 3, com o texto. É a posição consolidada das Juntas; lista vazia se nenhum trata."""
        doc = pergunta.carregar(self.settings)
        topicos = []
        for t in doc.buscar(consulta):
            n = self.fontes.registrar("entendimento", t.titulo, t.titulo, t.texto, doc.link)
            topicos.append({"n": n, "titulo": t.titulo, "texto": pergunta.recorte(t.texto, consulta, CHARS_TOPICO)})
        return {"consulta": consulta, "documento": doc.arquivo, "topicos": topicos}

    def buscar_legislacao(
        self,
        consulta: Annotated[
            str,
            Field(
                max_length=300,
                description=(
                    'Tema ("alvará de construção"), ou a citação de um auto como vem na decisão '
                    '("LEI 9725/09 - ART. 18").'
                ),
            ),
        ] = "",
        norma: Annotated[str, Field(max_length=60, description='Norma: "Lei 9.725", "Decreto 16.881".')] = "",
        artigo: Annotated[str, Field(max_length=20, description='Número do artigo: "18", "45-A".')] = "",
    ) -> dict[str, Any]:
        """Busca artigos da legislação municipal de Belo Horizonte, na redação vigente: por tema, pela citação de
        um auto, ou por norma e artigo. Diz se o artigo foi revogado e avisa quando ele não está no acervo
        (o acervo tem só as normas aplicadas pelas Juntas; não tem Constituição nem leis federais)."""
        leg = legislacao.carregar(self.settings)
        aviso = None
        if artigo:
            alvo = norma or consulta
            if not norma_citada(alvo):
                raise ArgumentoInvalido('Informe a norma do artigo, como "Lei 9.725" ou "Decreto 16.881".')
            achados = leg.artigo(alvo, artigo)
            if not achados:
                aviso = f"O art. {artigo} da {alvo} não está no acervo. Normas do acervo: {', '.join(leg.normas())}."
        elif citacoes(consulta):
            achados = leg.citados(consulta)
            if not achados:
                aviso = f"Nenhum dos artigos citados está no acervo. Normas do acervo: {', '.join(leg.normas())}."
        elif consulta.strip():
            if norma:  # tema dentro de uma norma
                chave = norma_citada(norma)
                achados = [d for d in leg.buscar(consulta, k=12) if legislacao.chave_da_categoria(d.norma) == chave]
                achados = achados[: legislacao.MAX_DISPOSITIVOS]
            else:
                achados = leg.buscar(consulta)
            if not achados:
                aviso = "Nenhum artigo vigente do acervo trata destes termos."
        else:
            raise ArgumentoInvalido("Informe a consulta, ou a norma e o artigo.")

        artigos = []
        for d in achados:
            texto = d.texto if not d.revogado else "(revogado)"
            n = self.fontes.registrar("legislacao", d.id, d.titulo, texto, d.link)
            artigos.append(
                {
                    "n": n,
                    "norma": d.norma,
                    "dispositivo": d.rotulo,
                    "contexto": d.contexto,
                    "revogado": d.revogado,
                    "texto": pergunta.recorte(texto, consulta or d.titulo, CHARS_ARTIGO),
                }
            )
        saida: dict[str, Any] = {"artigos": artigos}
        if aviso:
            saida["aviso"] = aviso
        return saida

    def contar_resultados(
        self,
        infracao: Annotated[
            str,
            Field(
                min_length=3,
                max_length=300,
                description='A infração, como aparece nos autos: "obra sem alvará", "DEIXAR DE CONSTRUIR PASSEIO".',
            ),
        ],
        instancia: Annotated[Instancia, Field(description="Instância das decisões contadas.")] = "todas",
    ) -> dict[str, Any]:
        """Conta, nos dados e não por estimativa, quantas decisões de uma infração tiveram cada resultado
        (indeferido, deferido, parcialmente deferido, não conhecido, extinto, diligência, sem resultado) e o
        efeito no auto (mantido, cancelado...), por instância. Use os números exatamente como vierem."""
        with closing(conectar(self.settings.indice)) as con:
            r = busca.contar_resultados(con, infracao, instancia)
        nomes = [i["infracao"] for i in r["infracoes"]]
        observacao: dict[str, Any] = {
            "infracoes": nomes[:MAX_INFRACOES_OBSERVACAO],
            "outras_infracoes": max(len(nomes) - MAX_INFRACOES_OBSERVACAO, 0),
            "total": r["total"],
            "sem_resultado": r["sem_resultado"],
        }
        if not r["total"]:
            if r["parecidas"]:
                observacao["parecidas"] = [p["infracao"] for p in r["parecidas"]]
                observacao["aviso"] = "Nenhuma infração com todos esses termos: tente uma das parecidas, pelo nome."
            else:
                observacao["aviso"] = "Nenhuma decisão do acervo tem infração com esses termos."
            return observacao
        titulo = f"Contagem no acervo: {nomes[0]}" + (f" e mais {len(nomes) - 1}" if len(nomes) > 1 else "")
        if instancia != "todas":
            titulo += f" ({instancia[0]}ª instância)"
        n = self.fontes.registrar("contagem", f"{instancia}|{'|'.join(sorted(nomes))}", titulo, resumo_contagem(r))
        if all(c["n"] != n for c in self.contagens):
            self.contagens.append({"n": n, **r})
        observacao.update(
            n=n,
            por_resultado=_nao_zero(r["por_resultado"]),
            por_efeito=_nao_zero(r["por_efeito"]),
            por_instancia={
                inst: {"total": c["total"], "sem_resultado": c["sem_resultado"], **_nao_zero(c["por_resultado"])}
                for inst, c in r["por_instancia"].items()
            },
        )
        return observacao

    # ---------- Execução pelo nome, como o modelo pede ----------

    def executar(self, nome: str, argumentos: dict[str, Any]) -> Observacao:
        """Valida os argumentos pela assinatura da ferramenta, executa e registra no log.

        Erros (ferramenta desconhecida, argumento inválido, acervo indisponível) voltam como
        `Observacao.erro`, para o modelo corrigir o pedido ou seguir sem essa fonte.
        """
        inicio = time.perf_counter()
        obs = Observacao(ferramenta=nome, argumentos=argumentos)
        try:
            if nome not in NOMES:
                raise ArgumentoInvalido(f"Ferramenta desconhecida: {nome}. Use uma de: {', '.join(NOMES)}.")
            validados = dict(modelo_dos_argumentos(nome).model_validate(argumentos))
            obs.dados = getattr(self, nome)(**validados)
            obs.resultados = _quantos(obs.dados)
        except ValidationError as exc:
            problemas = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'argumentos'}: {e['msg']}" for e in exc.errors())
            obs.erro = f"Argumentos inválidos ({problemas})."
        except ArgumentoInvalido as exc:
            obs.erro = str(exc)
        except (IndiceIndisponivel, EntendimentoIndisponivel, LegislacaoIndisponivel) as exc:
            log.error("ferramenta_sem_acervo", extra={"ferramenta": nome, "detalhe": str(exc)})
            obs.erro = "Esta parte do acervo está indisponível agora."
        except ConsultaInvalida:
            obs.erro = "Consulta inválida para a busca textual: use só palavras."
        obs.duracao_ms = round((time.perf_counter() - inicio) * 1000, 1)
        log.info(
            "agente_ferramenta",
            extra={
                "ferramenta": nome,
                "argumentos": argumentos_para_log(argumentos),
                "resultados": obs.resultados,
                "erro": obs.erro,
                "duracao_ms": obs.duracao_ms,
            },
        )
        return obs


def _quantos(dados: dict[str, Any]) -> int:
    for chave in ("decisoes", "topicos", "artigos"):
        if chave in dados:
            return len(dados[chave])
    return 1 if dados.get("total") else 0


def argumentos_para_log(argumentos: dict[str, Any]) -> dict[str, Any]:
    """Argumentos estruturados como vieram; texto livre só como número de caracteres."""
    return {
        (f"{k}_caracteres" if k in TEXTO_LIVRE else k): (len(str(v)) if k in TEXTO_LIVRE else v)
        for k, v in argumentos.items()
    }


# ---------- Schema a partir das assinaturas ----------


@cache
def modelo_dos_argumentos(nome: str) -> type[BaseModel]:
    """Modelo Pydantic dos argumentos de uma ferramenta, tirado da assinatura do método."""
    metodo = getattr(Ferramentas, nome)
    dicas = typing.get_type_hints(metodo, include_extras=True)
    campos: dict[str, Any] = {}
    for p in list(inspect.signature(metodo).parameters.values())[1:]:
        campos[p.name] = (dicas[p.name], ... if p.default is inspect.Parameter.empty else p.default)
    return create_model(f"Argumentos_{nome}", __config__=ConfigDict(extra="ignore"), **campos)


def descricao(nome: str) -> str:
    return " ".join((inspect.getdoc(getattr(Ferramentas, nome)) or "").split())


def _sem_titulos(schema: Any) -> Any:
    if isinstance(schema, dict):
        return {k: _sem_titulos(v) for k, v in schema.items() if k != "title"}
    if isinstance(schema, list):
        return [_sem_titulos(v) for v in schema]
    return schema


def definicoes() -> list[dict[str, Any]]:
    """As ferramentas no formato `tools` da OpenAI (o mesmo do Groq, Gemini, OpenRouter...)."""
    return [
        {
            "type": "function",
            "function": {
                "name": nome,
                "description": descricao(nome),
                "parameters": _sem_titulos(modelo_dos_argumentos(nome).model_json_schema()),
            },
        }
        for nome in NOMES
    ]
