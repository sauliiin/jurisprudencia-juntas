"""Resultado de cada decisão e o efeito dele no auto: a tabela fica só aqui.

O resultado (indeferido, deferido...) é lido por regra fixa no trecho "Dispositivo da decisão"
(treinar_ia.resultado_da_decisao), nunca por um modelo de linguagem. As contagens
(busca.contar_resultados) mostram sempre essas categorias originais; o efeito no auto é um
campo derivado, por esta tabela.

A tabela é separada por instância de propósito. Na 2ª instância há o reexame necessário
(recurso de ofício, art. 7º do Decreto 16.881/2018): a decisão da 1ª instância que cancela
multa acima de R$ 5.000 só vale depois de confirmada pela JIRFI. Num reexame, "mantenho a
decisão" quer dizer auto CANCELADO, o contrário do que "indeferido" significa num recurso do
autuado. Hoje a regra de leitura não classifica esses votos (119 dos 128 reexames do acervo
ficam "sem resultado"); se passar a classificar, ajuste a coluna da 2ª instância aqui.
"""

from __future__ import annotations

from typing import Final

SEM_RESULTADO: Final = "sem resultado"

# Na ordem em que aparecem nas contagens. O índice guarda NULL para "sem resultado".
CATEGORIAS: Final = (
    "indeferido",
    "deferido",
    "parcialmente deferido",
    "não conhecido",
    "extinto",
    "diligência",
    SEM_RESULTADO,
)

MANTIDO: Final = "mantido"
CANCELADO: Final = "cancelado"
PARCIAL: Final = "parcial"
MANTIDO_SEM_MERITO: Final = "mantido sem análise do mérito"
NAO_SE_APLICA: Final = "não se aplica"

EFEITOS: Final = (MANTIDO, CANCELADO, PARCIAL, MANTIDO_SEM_MERITO, NAO_SE_APLICA)

_PADRAO: Final = {
    "indeferido": MANTIDO,
    "deferido": CANCELADO,
    "parcialmente deferido": PARCIAL,
    "não conhecido": MANTIDO_SEM_MERITO,
    "extinto": NAO_SE_APLICA,
    "diligência": NAO_SE_APLICA,
    SEM_RESULTADO: NAO_SE_APLICA,
}

# Revisar a 2ª instância: veja o reexame necessário no topo do arquivo.
EFEITO_NO_AUTO: Final[dict[str, dict[str, str]]] = {
    "1a_instancia": dict(_PADRAO),
    "2a_instancia": dict(_PADRAO),
}


def categoria(resultado: str | None) -> str:
    """O resultado como aparece nas contagens: NULL ou desconhecido vira "sem resultado"."""
    return resultado if resultado in CATEGORIAS else SEM_RESULTADO


def efeito_no_auto(resultado: str | None, instancia: str) -> str:
    """Efeito da decisão no auto, pela tabela da instância ("não se aplica" se não houver)."""
    return EFEITO_NO_AUTO.get(instancia, _PADRAO).get(categoria(resultado), NAO_SE_APLICA)
