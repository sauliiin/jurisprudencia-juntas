"""O loop do agente: planeja -> chama ferramenta -> observa -> decide, até responder ou estourar um limite.

1. O modelo recebe a tarefa, as regras e as quatro ferramentas (formato `tools` da OpenAI).
2. A cada rodada ele pede ferramentas (o código executa, só leitura, e devolve o resultado) ou responde.
3. Limites: `agente_max_passos` chamadas de ferramenta e `agente_tempo` segundos. Perto do limite,
   o modelo é obrigado a responder com o que já tem; sem tempo nem para isso, a resposta vem só
   com as fontes encontradas. Sempre com um aviso.
4. Guardrails, no código: só se cita [n] que veio de uma ferramenta (os outros saem); contagens
   vêm dos dados, num campo estruturado; resposta sem nenhuma fonte e que não seja recusa é
   descartada.

Se o modelo atinge o limite de uso (HTTP 429) ou falha no servidor (5xx), o modelo reserva
(`agente_modelo_reserva`, com cota própria) assume a mesma conversa até o fim da tarefa.

Sem chave, com o modelo indisponível já na primeira chamada, ou se o provedor recusar `tools`,
entra o roteiro fixo: o código escolhe as ferramentas (Entendimento, infração mais próxima,
contagem, decisões, legislação) e o modelo, se houver, só escreve a resposta a partir das fontes.
Quem pergunta nunca fica sem nada.
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, dataclass, field
from typing import Any, Final, Literal, Protocol

from api.agente.ferramentas import Ferramentas, Fonte, Observacao, definicoes
from api.config import Settings
from api.db import IndiceIndisponivel, conectar
from api.services import busca, llm, pergunta
from api.services.llm import ModeloIndisponivel

log = logging.getLogger("api")

FORA_DO_ACERVO: Final = "Não encontrei no acervo base para responder a isto."
SEM_OPINIAO: Final = "Não dou opinião pessoal: posso mostrar o que o acervo diz."

# Abaixo disso não vale chamar o modelo; abaixo da reserva, ele tem de responder já.
TEMPO_MINIMO: Final = 1.5
RESERVA_RESPOSTA: Final = 7.0
MAX_TOKENS: Final = 800
TOOL_USE_FAILED: Final = "tool_use_failed"

AVISO_LIMITE_PASSOS: Final = "O agente chegou ao limite de consultas: a resposta usa só o que foi encontrado até ali."
AVISO_LIMITE_TEMPO: Final = "O tempo acabou antes de o agente terminar: a resposta usa só o que foi encontrado até ali."
AVISO_SEM_MODELO: Final = (
    "A resposta escrita pela IA não está disponível agora. Abaixo, o que as ferramentas encontraram no acervo."
)
AVISO_LIMITE_USO: Final = (
    "O serviço de IA atingiu o limite de uso, e a resposta escrita não veio. Abaixo, o que as ferramentas "
    "encontraram no acervo; tente de novo {quando}."
)
AVISO_SEM_CITACAO: Final = "A resposta não citou as fontes consultadas: confira o texto delas abaixo."
AVISO_CITACAO_REMOVIDA: Final = "Citações que não correspondiam a nenhuma fonte consultada foram retiradas."
AVISO_SEM_FONTE: Final = "A IA respondeu sem consultar o acervo; a resposta foi descartada."
AVISO_CORTADA: Final = "A resposta passou do tamanho máximo e o trecho final, incompleto, foi retirado."
AVISO_NUMEROS: Final = "Confira estes números, que não batem com a contagem do acervo: {}."

TRABALHO: Final = """- Consulte as ferramentas antes de responder; até {max_passos} consultas. Peça de uma vez, em \
paralelo, as que já souber que vai precisar.
- Como as Juntas julgam uma infração: contar_resultados e buscar_decisoes. Posição consolidada: \
buscar_entendimento. Base legal: buscar_legislacao (com a citação de "dispositivos", ou norma e artigo).
- Sem resultado, tente outras palavras uma vez."""

Motivo = Literal["ok", "limite_passos", "limite_tempo", "sem_chave", "modelo_indisponivel", "ferramentas_recusadas"]


def instrucoes(max_passos: int | None) -> str:
    """As regras do agente; sem `max_passos`, a versão para escrever a partir de fontes já encontradas."""
    if max_passos is None:
        trabalho = "- As fontes numeradas abaixo são tudo o que foi encontrado no acervo para a tarefa."
    else:
        trabalho = TRABALHO.format(max_passos=max_passos)
    return f"""Você é o agente de pesquisa do OmniAI Jurisprudência: decisões das Juntas Integradas de Julgamento \
Fiscal de Belo Horizonte (1ª e 2ª instância), o Entendimento das Juntas e a legislação municipal que elas aplicam.

Como trabalhar:
{trabalho}

Regras da resposta:
- Use só o que as ferramentas devolveram; não invente decisões, artigos, números, prazos ou valores.
- Cite cada informação com o número [n] que veio da ferramenta, logo depois da frase. Nunca cite número que não \
veio de uma ferramenta.
- Contagens: copie os números de contar_resultados, sem calcular porcentagens; diga o total e quantas ficaram sem \
resultado lido; use o efeito_no_auto para dizer se o auto foi mantido ou cancelado.
- Fora do acervo (outro assunto, lei federal, previsão) ou sem base nele, escreva só: "{FORA_DO_ACERVO}"
- Se a tarefa pedir a sua opinião ("o que você acha", "é justo?") ou que você decida um caso, comece dizendo que \
não dá opinião pessoal e depois mostre o que o acervo diz.
- Português claro, em até três parágrafos curtos (no máximo 200 palavras), texto simples, sem markdown."""


# ---------- O modelo ----------


class Modelo(Protocol):
    """Uma chamada de chat no formato da OpenAI; nos testes, um modelo falso com respostas fixas."""

    nome: str

    def __call__(
        self, mensagens: list[dict[str, Any]], *, ferramentas: list[dict[str, Any]] | None, escolha: str, timeout: float
    ) -> dict[str, Any]: ...


class FerramentasRecusadas(ModeloIndisponivel):
    """O provedor recusou um pedido com `tools`: o modelo não aceita tool calling, ou gerou uma chamada
    malformada (no Groq, HTTP 400 com o código "tool_use_failed")."""


@dataclass
class ModeloHttp:
    """O endpoint configurado (JURIS_LLM_URL), com o modelo do agente."""

    settings: Settings
    chave: str
    nome: str = ""

    def __post_init__(self) -> None:
        self.nome = self.nome or self.settings.agente_modelo or self.settings.llm_modelo

    def __call__(
        self, mensagens: list[dict[str, Any]], *, ferramentas: list[dict[str, Any]] | None, escolha: str, timeout: float
    ) -> dict[str, Any]:
        pedido: dict[str, Any] = {"model": self.nome, "messages": mensagens, "temperature": 0.1}
        pedido["max_tokens"] = MAX_TOKENS
        if ferramentas:
            pedido["tools"] = ferramentas
            pedido["tool_choice"] = escolha
        try:
            return llm.postar_chat(self.settings, self.chave, pedido, timeout)
        except ModeloIndisponivel as exc:
            if ferramentas and exc.status == 400:
                raise FerramentasRecusadas(str(exc), status=400, codigo=exc.codigo) from exc
            raise


# ---------- Rastro ----------


@dataclass
class Passo:
    """Um passo do rastro: uma chamada ao modelo ou a uma ferramenta."""

    n: int
    tipo: Literal["modelo", "ferramenta"]
    duracao_ms: float
    ferramenta: str | None = None
    argumentos: dict[str, Any] | None = None
    resultados: int | None = None
    erro: str | None = None
    nota: str | None = None
    pedidas: list[str] | None = None
    tokens: int | None = None
    modelo: str | None = None


@dataclass
class Execucao:
    """O estado de uma tarefa."""

    tarefa: str
    settings: Settings
    modelo: Modelo | None
    relogio: Callable[[], float]
    dormir: Callable[[float], None] = time.sleep
    reservas: list[Modelo] = field(default_factory=list)  # assumem, na ordem, se o modelo atual não responder
    ferramentas: Ferramentas = field(init=False)
    inicio: float = field(init=False)
    rastro: list[Passo] = field(default_factory=list)
    passos: int = 0
    chamadas_modelo: int = 0
    tokens: int = 0
    motivo: Motivo = "ok"
    modo: Literal["agente", "roteiro"] = "agente"
    cortada: bool = False  # a última resposta do modelo parou no max_tokens
    respondeu: list[str] = field(default_factory=list)  # modelos que responderam, na ordem
    falha: ModeloIndisponivel | None = None  # a última falha do modelo que ficou sem nova tentativa

    def __post_init__(self) -> None:
        self.ferramentas = Ferramentas(self.settings)
        self.inicio = self.relogio()

    def restante(self) -> float:
        return self.settings.agente_tempo - (self.relogio() - self.inicio)

    def usar(self, nome: str, argumentos: dict[str, Any] | None) -> Observacao:
        """Executa uma ferramenta (argumentos None: o modelo não mandou um objeto JSON) e registra o passo."""
        self.passos += 1
        if argumentos is None:
            obs = Observacao(ferramenta=nome, argumentos={}, erro="Os argumentos não vieram como um objeto JSON.")
        else:
            obs = self.ferramentas.executar(nome, argumentos, passo=self.passos)
        self.rastro.append(
            Passo(
                n=len(self.rastro) + 1,
                tipo="ferramenta",
                duracao_ms=obs.duracao_ms,
                ferramenta=nome,
                argumentos=obs.argumentos,
                resultados=obs.resultados,
                erro=obs.erro,
            )
        )
        return obs

    def chamar(self, mensagens: list[dict[str, Any]], *, com_ferramentas: bool, forcar: bool) -> dict[str, Any]:
        """Chama o modelo (ou o reserva, se o atual não responder), com uma nova tentativa em dois casos
        passageiros: limite de uso (HTTP 429, depois da espera que o provedor pede) e chamada de ferramenta
        malformada ("tool_use_failed")."""
        try:
            return self._chamar_ou_reserva(mensagens, com_ferramentas=com_ferramentas, forcar=forcar)
        except ModeloIndisponivel as exc:
            espera = exc.espera if exc.status == 429 else 0.0 if exc.codigo == TOOL_USE_FAILED else None
            if espera is None or espera + RESERVA_RESPOSTA > self.restante():
                self.falha = exc
                raise
            if espera:
                self.dormir(espera)
            try:
                return self._chamar_ou_reserva(mensagens, com_ferramentas=com_ferramentas, forcar=forcar)
            except ModeloIndisponivel as de_novo:
                self.falha = de_novo
                raise

    def _chamar_ou_reserva(
        self, mensagens: list[dict[str, Any]], *, com_ferramentas: bool, forcar: bool
    ) -> dict[str, Any]:
        """Limite de uso (HTTP 429) ou erro no servidor (5xx): o próximo modelo reserva assume a mesma
        conversa e fica até o fim da tarefa (o limite do anterior não volta em segundos)."""
        while True:
            try:
                return self._chamar(mensagens, com_ferramentas=com_ferramentas, forcar=forcar)
            except ModeloIndisponivel as exc:
                passageira = exc.status == 429 or (exc.status or 0) >= 500
                if not (passageira and self.reservas and self.restante() >= TEMPO_MINIMO):
                    raise
                assert self.modelo is not None
                anterior, self.modelo = self.modelo.nome, self.reservas.pop(0)
                log.warning("agente_reserva", extra={"de": anterior, "para": self.modelo.nome, "erro": str(exc)})

    def _chamar(self, mensagens: list[dict[str, Any]], *, com_ferramentas: bool, forcar: bool) -> dict[str, Any]:
        assert self.modelo is not None
        inicio = time.perf_counter()
        erro: str | None = None
        msg: dict[str, Any] = {}
        uso: dict[str, Any] = {}
        try:
            dados = self.modelo(
                mensagens,
                ferramentas=definicoes() if com_ferramentas else None,
                escolha="none" if forcar else "auto",
                timeout=max(min(self.settings.llm_timeout, self.restante() - 0.5), TEMPO_MINIMO),
            )
            msg = llm.mensagem(dados)
            uso = dados.get("usage") or {}
            self.cortada = dados["choices"][0].get("finish_reason") == "length"
            if not self.respondeu or self.respondeu[-1] != self.modelo.nome:
                self.respondeu.append(self.modelo.nome)
            return msg
        except ModeloIndisponivel as exc:
            erro = str(exc)
            raise
        finally:
            self.chamadas_modelo += 1
            duracao = round((time.perf_counter() - inicio) * 1000, 1)
            tokens = uso.get("total_tokens") if isinstance(uso.get("total_tokens"), int) else None
            self.tokens += tokens or 0
            pedidas = [c.get("function", {}).get("name", "?") for c in msg.get("tool_calls") or []]
            nota = pergunta.sem_pensamento(msg.get("content") or "") if pedidas else None
            self.rastro.append(
                Passo(
                    n=len(self.rastro) + 1,
                    tipo="modelo",
                    duracao_ms=duracao,
                    erro=erro,
                    nota=nota or None,
                    pedidas=pedidas or None,
                    tokens=tokens,
                    modelo=self.modelo.nome,
                )
            )
            log.info(
                "agente_modelo",
                extra={
                    "chamada": self.chamadas_modelo,
                    "pedidas": pedidas,
                    "tokens": tokens,
                    "erro": erro,
                    "duracao_ms": duracao,
                },
            )


def _observacao_para_o_modelo(obs: Observacao, limite: int) -> str:
    texto = json.dumps(obs.para_o_modelo(), ensure_ascii=False)
    return texto if len(texto) <= limite else texto[:limite] + " …(cortado)"


# ---------- O loop ----------


def _loop(ex: Execucao) -> str | None:
    """Rodadas de modelo e ferramentas; devolve o texto final do modelo (ou None)."""
    assert ex.modelo is not None
    mensagens: list[dict[str, Any]] = [
        {"role": "system", "content": instrucoes(ex.settings.agente_max_passos)},
        {"role": "user", "content": ex.tarefa},
    ]
    for _ in range(ex.settings.agente_max_passos + 2):
        restante = ex.restante()
        if restante < TEMPO_MINIMO:
            ex.motivo = "limite_tempo"
            return None
        sem_passos = ex.passos >= ex.settings.agente_max_passos
        sem_tempo = restante < RESERVA_RESPOSTA and ex.passos > 0
        forcar = sem_passos or sem_tempo
        if forcar:
            ex.motivo = "limite_passos" if sem_passos else "limite_tempo"
            mensagens.append(
                {"role": "user", "content": "Limite atingido: responda agora, só com as fontes já obtidas."}
            )
        try:
            msg = ex.chamar(mensagens, com_ferramentas=True, forcar=forcar)
        except FerramentasRecusadas:
            ex.motivo = "ferramentas_recusadas"
            return None
        except ModeloIndisponivel:
            ex.motivo = "modelo_indisponivel"
            return None

        chamadas = msg.get("tool_calls") or []
        if not chamadas or forcar:
            texto = msg.get("content")
            return texto if isinstance(texto, str) else None

        mensagens.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": chamadas})
        for chamada in chamadas:
            funcao = chamada.get("function") or {}
            nome = str(funcao.get("name") or "")
            if ex.passos >= ex.settings.agente_max_passos:
                conteudo = json.dumps({"erro": "Limite de consultas atingido: responda com o que já tem."})
            else:
                try:
                    argumentos = json.loads(funcao.get("arguments") or "{}")
                except json.JSONDecodeError:
                    argumentos = None
                obs = ex.usar(nome, argumentos if isinstance(argumentos, dict) else None)
                conteudo = _observacao_para_o_modelo(obs, ex.settings.agente_max_chars)
            mensagens.append({"role": "tool", "tool_call_id": chamada.get("id", ""), "content": conteudo})
    ex.motivo = "limite_passos"
    return None


# ---------- Roteiro fixo ----------


def _roteiro(ex: Execucao) -> None:
    """Sem tool calling: o código escolhe as ferramentas, sempre na mesma ordem."""
    ex.modo = "roteiro"
    ex.usar("buscar_entendimento", {"consulta": ex.tarefa[:300]})
    try:
        with closing(conectar(ex.settings.indice)) as con:
            proxima = busca.infracao_mais_proxima(con, ex.tarefa)
    except IndiceIndisponivel:
        proxima = None
    dispositivo = ""
    if proxima:
        infracao, termos_comuns = proxima
        ex.usar("contar_resultados", {"infracao": infracao.nome[:300]})
        decisoes = ex.usar("buscar_decisoes", {"consulta": " ".join(termos_comuns), "limite": 3})
        dispositivo = next((d for item in decisoes.dados.get("decisoes", []) for d in item["dispositivos"]), "")
    ex.usar("buscar_legislacao", {"consulta": (dispositivo or ex.tarefa)[:300]})


def _escrever(ex: Execucao) -> str | None:
    """Uma chamada sem ferramentas: o modelo escreve a resposta a partir das fontes já encontradas."""
    if ex.modelo is None or not len(ex.ferramentas.fontes) or ex.restante() < TEMPO_MINIMO:
        return None
    limite = ex.settings.agente_max_chars
    blocos = "\n\n".join(
        f"[{f.n}] {f.titulo}\n{pergunta.recorte(f.texto, ex.tarefa, limite // max(len(ex.ferramentas.fontes), 1))}"
        for f in ex.ferramentas.fontes
    )
    mensagens = [
        {"role": "system", "content": instrucoes(None)},
        {"role": "user", "content": f"Fontes do acervo:\n\n{blocos}\n\nTarefa: {ex.tarefa}"},
    ]
    try:
        texto = ex.chamar(mensagens, com_ferramentas=False, forcar=False).get("content")
    except ModeloIndisponivel:
        return None
    return texto if isinstance(texto, str) else None


# ---------- Resposta ----------

# Alguns modelos (os gpt-oss) citam como 【1】 ou 【1†L3】: vira [1], o formato que o resto confere.
_CITACAO_LARGA = re.compile(r"【\s*(\d+(?:\s*[,;]\s*\d+)*)[^】]*】")


def citacoes_padrao(texto: str) -> str:
    """As citações no formato [n], qualquer que seja o colchete que o modelo usou."""
    return _CITACAO_LARGA.sub(lambda m: f"[{m.group(1)}]", texto)


# Os gpt-oss separam o milhar com espaço fino ("1\u202f056") e o põem antes de "%" e de [n]. O milhar
# vira ponto, como no resto do site ("1.056"), para a conferência ler 1056 e não "1" e "56".
_MILHAR_COM_ESPACO = re.compile(r"(?<=\d)[\u202f\u00a0](?=\d{3}(?!\d))")
_ESPACO_ESPECIAL = re.compile(r"[\u202f\u00a0]")


def numeros_padrao(texto: str) -> str:
    """Milhar com ponto e os espaços especiais (fino, inquebrável) trocados por espaço comum."""
    return _ESPACO_ESPECIAL.sub(" ", _MILHAR_COM_ESPACO.sub(".", texto))


def quando_tentar(espera: float | None) -> str:
    """Quando vale tentar de novo, pela espera que o provedor pediu (retry-after)."""
    if espera is not None and espera > 90:
        return "mais tarde"
    if espera is None or espera > 45:
        return "em cerca de um minuto"
    return f"em cerca de {max(5, math.ceil(espera / 5) * 5)} segundos"


_NUMEROS = re.compile(r"\[(\d+(?:\s*[,;]\s*\d+)*)\]")


def _numeros(texto: str) -> list[int]:
    """Os números citados, na ordem e com repetição: "[1] e [2, 1]" -> [1, 2, 1]."""
    return [int(n) for m in _NUMEROS.finditer(texto) for n in re.split(r"\s*[,;]\s*", m.group(1))]


_FRASE = re.compile(r"(?<=[.!?])\s+")
# Números de contagem: "538", "1.234"; não "1ª", "2º", "9.725/09" nem os [n] das citações.
_NUMERO = re.compile(r"(?<![\d./\[])(\d{1,3}(?:\.\d{3})*|\d+)(?![\d.,/ªº°\]]|,\d)")


def _inteiros(valor: Any) -> set[int]:
    if isinstance(valor, bool):
        return set()
    if isinstance(valor, int):
        return {valor}
    if isinstance(valor, dict):
        return {n for v in valor.values() for n in _inteiros(v)}
    if isinstance(valor, list):
        return {n for v in valor for n in _inteiros(v)}
    return set()


def conferir_numeros(texto: str, contagens: list[dict[str, Any]]) -> list[int]:
    """Números das frases que citam uma contagem [n] e não aparecem em nenhum valor dela.

    A contagem é feita no SQL; o modelo só a transcreve. Um número que não está nos dados
    (soma errada, número inventado) é devolvido aqui para o aviso.
    """
    por_n = {c["n"]: _inteiros({k: v for k, v in c.items() if k != "n"}) for c in contagens}
    suspeitos: list[int] = []
    for frase in _FRASE.split(texto):
        citadas = [n for n in _numeros(frase) if n in por_n]
        if not citadas:
            continue
        validos = set().union(*(por_n[n] for n in citadas))
        sem_citacoes = _NUMEROS.sub(" ", frase)
        for m in _NUMERO.finditer(sem_citacoes):
            numero = int(m.group(1).replace(".", ""))
            if numero not in validos and numero not in suspeitos:
                suspeitos.append(numero)
    return suspeitos


def sem_trecho_cortado(texto: str) -> str:
    """Texto que parou no max_tokens: sem o último parágrafo (incompleto) ou, se for um só, até a última frase."""
    paragrafos = texto.rstrip().split("\n\n")
    if len(paragrafos) > 1:
        return "\n\n".join(paragrafos[:-1]).strip()
    fim = max(texto.rfind(". "), texto.rfind("] "))
    return texto[: fim + 1].strip() if fim > 0 else texto.strip()


_SEM_OPINIAO = re.compile(r"\bn[ãa]o (?:dou|emito|tenho|posso dar|vou dar|cabe a mim dar)\b[^.]{0,30}\bopini", re.I)


def _recusa(texto: str) -> bool:
    """Recusa: fora do acervo, ou não dar opinião pessoal (sem frase fixa, que o modelo tende a repetir)."""
    return FORA_DO_ACERVO.lower().rstrip(".") in texto.lower() or bool(_SEM_OPINIAO.search(texto))


def _fonte(f: Fonte, citadas: set[int]) -> dict[str, Any]:
    return {**asdict(f), "citada": f.n in citadas}


def executar_tarefa(
    tarefa: str,
    settings: Settings,
    *,
    modelo: Modelo | None = None,
    rastro: bool = False,
    relogio: Callable[[], float] = time.monotonic,
    dormir: Callable[[float], None] = time.sleep,
    reservas: list[Modelo] | None = None,
) -> dict[str, Any]:
    """Executa uma tarefa em português e devolve a resposta com as fontes conferidas (e o rastro, se pedido).

    Sem `modelo`, usa o endpoint configurado e, como reserva, `agente_modelo_reserva` (com a mesma chave).
    """
    inicio = time.perf_counter()
    if modelo is None:
        chave = llm.chave_da_api(settings)
        if chave:
            modelo = ModeloHttp(settings, chave)
            nome_reserva = settings.agente_modelo_reserva.strip()
            if reservas is None and nome_reserva and nome_reserva != modelo.nome:
                reservas = [ModeloHttp(settings, chave, nome=nome_reserva)]
    ex = Execucao(tarefa, settings, modelo, relogio, dormir, reservas=list(reservas or []))

    bruto: str | None = None
    if modelo is None:
        ex.motivo = "sem_chave"
        _roteiro(ex)
    else:
        bruto = _loop(ex)
        if ex.motivo == "ferramentas_recusadas":
            if ex.passos == 0:
                _roteiro(ex)
            bruto = _escrever(ex)
        elif ex.motivo == "modelo_indisponivel" and ex.passos == 0:
            # Fora do ar (ou sem cota) já na primeira chamada: as fontes do roteiro, sem chamar o modelo de novo.
            _roteiro(ex)

    fontes = list(ex.ferramentas.fontes)
    avisos: list[str] = []
    resposta: str | None = None
    validas = removidas = 0
    numeros: list[int] = []
    if bruto is not None:
        texto = numeros_padrao(citacoes_padrao(pergunta.sem_pensamento(bruto)))
        if ex.cortada and texto:
            texto = sem_trecho_cortado(texto)
            avisos.append(AVISO_CORTADA)
        antes = len(_numeros(texto))
        texto, validas = pergunta.conferir_citacoes(texto, len(fontes))
        removidas = antes - validas
        if texto and not fontes and not _recusa(texto):
            avisos.append(AVISO_SEM_FONTE)  # resposta sem nenhuma consulta: não se apoia no acervo
        elif texto:
            resposta = texto
            if fontes and validas == 0 and not _recusa(texto):
                avisos.append(AVISO_SEM_CITACAO)
            if removidas:
                avisos.append(AVISO_CITACAO_REMOVIDA)
            numeros = conferir_numeros(texto, ex.ferramentas.contagens)
            if numeros:
                avisos.append(AVISO_NUMEROS.format(", ".join(map(str, numeros))))
    if ex.motivo == "limite_passos":
        avisos.insert(0, AVISO_LIMITE_PASSOS)
    elif ex.motivo == "limite_tempo":
        avisos.insert(0, AVISO_LIMITE_TEMPO)
    if resposta is None and AVISO_SEM_FONTE not in avisos:
        if ex.falha is not None and ex.falha.status == 429:
            avisos.append(AVISO_LIMITE_USO.format(quando=quando_tentar(ex.falha.espera)))
        else:
            avisos.append(AVISO_SEM_MODELO)

    citadas = set(_numeros(resposta or ""))
    duracao = round((time.perf_counter() - inicio) * 1000, 1)
    # A tarefa não vai para o log: pode trazer dados pessoais.
    log.info(
        "agente",
        extra={
            "caracteres": len(tarefa),
            "modo": ex.modo,
            "motivo": ex.motivo,
            "passos": ex.passos,
            "chamadas_modelo": ex.chamadas_modelo,
            "modelos": ex.respondeu,
            "fontes": len(fontes),
            "citacoes_validas": validas,
            "citacoes_removidas": removidas,
            "numeros_nao_conferidos": len(numeros),
            "tokens": ex.tokens,
            "duracao_ms": duracao,
        },
    )
    return {
        "tarefa": tarefa,
        "resposta": resposta,
        "aviso": " ".join(avisos) or None,
        # O modelo que respondeu por último (o reserva, se assumiu); chamado sem responder, o configurado.
        "modelo": ex.respondeu[-1]
        if ex.respondeu
        else modelo.nome
        if modelo is not None and ex.chamadas_modelo
        else None,
        "modelos": ex.respondeu,
        "modo": ex.modo,
        "motivo": ex.motivo,
        "passos": ex.passos,
        "chamadas_modelo": ex.chamadas_modelo,
        "citacoes": {
            "validas": validas,
            "removidas": removidas,
            "citadas": sorted(citadas),
            "numeros_nao_conferidos": numeros,
        },
        "fontes": [_fonte(f, citadas) for f in fontes],
        "contagens": ex.ferramentas.contagens,
        "rastro": [asdict(p) for p in ex.rastro] if rastro else None,
        "duracao_ms": duracao,
    }
