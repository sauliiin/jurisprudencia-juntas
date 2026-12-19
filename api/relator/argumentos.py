"""Tipos de argumento mais comuns nas defesas de 1ª instância, reconhecidos por expressões.

A mesma classificação vale para o acervo (na montagem do índice) e para os argumentos de uma defesa
nova: é ela que liga um argumento aos precedentes que trataram do mesmo ponto. É feita em código,
sem modelo de linguagem, para ser reprodutível e auditável.
"""

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TipoArgumento:
    id: str
    rotulo: str
    padroes: tuple[re.Pattern[str], ...]


def _p(*expressoes: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(e) for e in expressoes)


# Expressões sobre o texto sem acentos e em minúsculas (veja `normalizar`).
TIPOS: tuple[TipoArgumento, ...] = (
    TipoArgumento(
        "prorrogacao_prazo",
        "Pede mais prazo para cumprir",
        _p(
            r"\b(prorroga\w*|dilac\w*|dilat\w*)\b",
            r"\b(mais|novo|maior|adicional|concess\w+ de|conceder|dar) (um )?prazo\b",
            r"\bprazo (maior|adicional|suplementar|extra)\b",
            r"\b(requer\w*|solicit\w*|pede|pedido de) (um |o |de )?prazo\b",
            r"\b(tempo habil|mais tempo)\b",
        ),
    ),
    TipoArgumento(
        "regularizacao_em_andamento",
        "Regularização em andamento na Prefeitura",
        _p(
            r"\b(processo|pedido|requerimento|projeto) (de |para )?(regulariza\w+|aprova\w+|licenciamento|baixa)\b",
            r"\b(em andamento|em analise|em tramitacao|aguardando (a )?(aprovacao|analise|vistoria|emissao))\b",
            r"\b(protocol\w+) (o |um |junto )?\w*\s*(pedido|processo|projeto|requerimento)",
            r"\bdando entrada\b|\bdei entrada\b|\bdemos entrada\b",
        ),
    ),
    TipoArgumento(
        "regularizou_depois",
        "Cumpriu ou regularizou depois da autuação",
        _p(
            r"\bja (foi|foram|esta|estao|se encontra\w*) (devidamente )?"
            r"(limp\w+|roçad\w+|rocad\w+|regulariza\w+|sanad\w+|resolvid\w+|realizad\w+|conclui\w+|reparad\w+"
            r"|consertad\w+|retirad\w+|removid\w+|cumprid\w+|feit\w+|executad\w+)",
            r"\b(foi|foram) (devidamente )?(limp\w+|rocad\w+|regularizad\w+|reparad\w+|consertad\w+|retirad\w+"
            r"|removid\w+)\b",
            r"\b(providenciamos|providenciei|regularizamos|regularizei|limpamos|limpei|reformamos|reformei"
            r"|consertamos|consertei|retiramos|retirei|sanamos|sanei|cumprimos|cumpri)\b",
            r"\b(fotos?|registros? fotografic\w+) (em anexo|anexad\w+|comprova\w+|demonstra\w+)",
            r"\b(ja (foi|foram) (corrigid\w+|sanad\w+|atendid\w+)|(houve|realizou|realizamos) o cumprimento"
            r"|cumprimento integral|(foi|foram) (corrigid\w+|executad\w+|atendid\w+|realizad\w+))\b",
            r"\bem fase (final|de conclusao)\b",
        ),
    ),
    TipoArgumento(
        "ja_regular",
        "Já estava regular na data da autuação",
        _p(
            r"\b(possu\w+|tem|temos|tenho|detem) (o |a |um |uma )?(devido |devida )?"
            r"(alvara|licenca|certidao|laudo|habite-?se|baixa)\b",
            r"\b(ja (possu\w+|tinha|havia)|na data d\w (vistoria|autuacao|fiscalizacao)).{0,40}"
            r"(alvara|licenca|certidao|laudo|limp\w+|regular)",
            r"\bestava (limp\w+|rocad\w+|regular\w*|em dia)\b",
        ),
    ),
    TipoArgumento(
        "nega_o_fato",
        "Nega o fato constatado pela fiscalização",
        _p(
            r"\bnao (havia|tinha|tem|existe|existia|estava|estavam|houve|ha|possui|ocorreu|ocorre)\b"
            r".{0,40}\b(mato|lixo|entulho|material|materiais|mercadori\w+|mesas?|cadeiras?|ruido|som|musica"
            r"|obra|engenho|placa|veiculo|carro|irregularidade|no local|nenhum\w*)\b",
            r"\b(ja nao estava|nao se encontrava|nao procede|improcede\w*|equivoc\w+|engano)\b",
            r"\b(suposta|supostamente|alegada) (irregularidade|infracao)\b",
        ),
    ),
    TipoArgumento(
        "questao_judicial",
        "Questão judicial ou de propriedade em discussão",
        _p(
            r"\b(usucapiao|inventario|espolio|heranca|partilha|reintegracao de posse|acao judicial|processo judicial"
            r"|poder judiciario|transitad\w+ em julgado|liminar|vara (civel|de registros?|de familia))\b",
        ),
    ),
    TipoArgumento(
        "nao_responsavel",
        "Não é o proprietário ou responsável",
        _p(
            r"\bnao (sou|e|somos|era|sao) (mais )?(o |a |os |as )?(proprietari\w+|dono\w*|responsave\w+|possuidor\w*)",
            r"\b(vendid\w+|vendi|vendemos|alienad\w+|locad\w+|alugad\w+|inquilin\w+|locatari\w+|arrendad\w+)\b",
            r"\b(ilegitimidade passiva|terceiro|outro proprietario|antigo proprietario|novo proprietario)\b",
            r"\bcontrato de (compra e venda|gaveta|locacao|aluguel)\b",
            r"\b(nao (e|sao) (meu|minha|nosso|nossa|dele|dela)|pertence\w*,? (na realidade|na verdade)?,? a[o]?\b)",
            r"\b(vizinh\w+|condomini\w+|sindic\w+)\b.{0,60}\b(responsav\w+|colocad\w+|deixad\w+|fez|fazendo)\b",
        ),
    ),
    TipoArgumento(
        "sem_notificacao",
        "Não foi notificado ou orientado antes",
        _p(
            r"\b(nao|nunca|sem) (fui|foi|fomos|ter sido|recebi|recebemos|houve|teve|ter recebido)"
            r".{0,30}(notifica\w+|avis\w+|orienta\w+|intima\w+|comunica\w+)",
            r"\b(dupla visita|notificacao previa|carater orientativo|orientativ\w+)\b",
            r"\bsem (previa )?(notificacao|aviso|orientacao)\b",
            r"\bem (momento|tempo) algum .{0,25}(notificad\w+|avisad\w+|orientad\w+|intimad\w+)",
        ),
    ),
    TipoArgumento(
        "vicio_formal",
        "Vício formal ou nulidade do auto",
        _p(
            r"\b(nulidade|nulo|nula|vicio\w*|erro material|irregularidade formal)\b",
            r"\b(endereco|numero|nome|indice cadastral) (errad\w+|incorret\w+|divergente|equivocad\w+)\b",
            r"\b(contraditorio|ampla defesa|devido processo legal|cerceamento)\b",
            r"\b(nao (consta|contem|informa|indica)|ausencia d\w).{0,40}(fundamenta\w+|dispositivo|medida|assinatura"
            r"|identificacao)",
        ),
    ),
    TipoArgumento(
        "razoabilidade",
        "Razoabilidade, boa-fé ou valor da multa",
        _p(
            r"\b(razoabilidade|proporcionalidade|desproporcional\w*|excessiv\w+|abusiv\w+|confiscat\w+|exorbitante\w*)\b",
            r"\b(boa[- ]fe|primeira vez|primari\w+|nunca (fui|foi) autuad\w+)\b",
            r"\b(valor|montante) (da |de )?multa\b",
            r"\b(advertencia|reduc\w+ d\w multa|reduzir a multa)\b",
        ),
    ),
    TipoArgumento(
        "situacao_pessoal",
        "Dificuldade financeira, saúde ou outra situação pessoal",
        _p(
            r"\b(dificuldades? financeir\w+|condic\w+ financeir\w+|situacao financeira|sem condic\w+|nao (tenho|temos)"
            r" (condic\w+|dinheiro|recursos))\b",
            r"\b(desempreg\w+|aposentad\w+|idos[oa]|doenca|enferm\w+|tratamento|cirurgia|internad\w+|cancer|luto"
            r"|falecimento|faleceu|gravidez|gestante)\b",
            r"\b(pandemia|covid|crise)\b",
            r"\b(baixa renda|renda familiar|sustento|filhos? pequen\w+)\b",
            r"\b(materias?|questoes?|razoes?) de ordem pessoal\b",
        ),
    ),
    TipoArgumento(
        "desconhecimento",
        "Desconhecia a exigência",
        _p(
            r"\b(desconhec\w+|nao (sabia|tinha conhecimento|tinhamos conhecimento|conhecia)|desconhecimento)\b",
            r"\b(falta de|sem) (conhecimento|informac\w+)\b",
        ),
    ),
    TipoArgumento(
        "culpa_de_terceiro",
        "Causa atribuída a terceiro ou ao poder público",
        _p(
            r"\b(copasa|cemig|sudecap|urbel|slu|bhtrans|concessionaria|prefeitura (danificou|quebrou|fez))\b",
            r"\b(arvores?|raiz(es)?) .{0,40}(quebr\w+|danific\w+|levant\w+)",
            r"\b(vandal\w+|vandalismo|invasor\w*|invadid\w+|terceiros? (jogam|jogaram|descartam|depositam))\b",
            r"\b(descarte irregular|jogam lixo|despejam)\b",
        ),
    ),
)

TIPOS_POR_ID = {t.id: t for t in TIPOS}


def normalizar(texto: str) -> str:
    """Minúsculas, sem acentos e com espaços simples."""
    sem_acento = unicodedata.normalize("NFKD", texto.lower())
    return re.sub(r"\s+", " ", "".join(c for c in sem_acento if not unicodedata.combining(c)))


def classificar(texto: str) -> list[str]:
    """Os tipos de argumento presentes no texto, na ordem de TIPOS."""
    normal = normalizar(texto)
    return [t.id for t in TIPOS if any(p.search(normal) for p in t.padroes)]
