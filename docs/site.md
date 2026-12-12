# Site, IA e atualização

Como o site estático funciona, como a IA do navegador é treinada e como a atualização completa
publica o acervo. O pipeline que gera os JSONL (Drive, leitura dos arquivos, autos de infração e
máscara do autuado) está no [jurisprudencia-extrator](https://github.com/sauliiin/jurisprudencia-extrator).

## Site Público (GitHub Pages)

O site estático fica em:

```text
index.html
.nojekyll
site_publico/
site_data/votos.jsonl
```

Ele foi feito para funcionar no GitHub Pages sem backend: a busca roda no
navegador carregando `site_data/votos.jsonl`, e a prévia/abertura dos arquivos
usa o preview público do Google Drive.

O site permite:

- busca por significado (IA), que é o padrão nas Decisões e na Legislação; consulta
  com número (auto, protocolo, artigo) ou sem termo conhecido pela IA cai
  automaticamente na busca por expressão;
- busca por expressão, padrão nos Pareceres;
- busca por palavras, exigindo que todas estejam no documento;
- destaque amarelo dos termos encontrados na prévia textual;
- filtro por resultado (Deferido, que inclui o parcialmente deferido; Indeferido; Não conhecido,
  que inclui o extinto; Diligência), pelo mesmo resultado da etiqueta: o do nome do arquivo ou,
  se ele não diz, o lido do dispositivo. Na API, `/api/search?resultado=` usa a coluna
  `grupo_resultado` do índice, montada pela mesma regra (`api/services/resultados.py`);
- filtro por instância;
- filtro por mês/ano sem reindexar, usando busca oculta por expressões como
  `maio de 2025`;
- filtro só por ano, usando busca oculta por expressões como `de 2025`;
- prévia de PDF pelo Drive;
- prévia textual para `.doc`, `.docx`, `.txt` e `.rtf`;
- botão `Abrir inteiro` apontando para o arquivo público no Drive.

O botão de modo no topo alterna entre três buscas: Decisões (`site_publico/`) →
Pareceres (`site_publico/pareceres/`) → Legislação (`site_publico/legislacao/`) →
Decisões. Pareceres e Legislação usam o mesmo código (`site_publico/pareceres/app.js`)
e os mesmos filtros: categoria e Expressão/Palavras, sem instância, mês e ano. A
página da Legislação troca o acervo e os rótulos pelos atributos `data-*` do
`<body>` e liga a IA da legislação (`data-ia`).

Para testar localmente no mesmo modo estático do GitHub Pages:

```bash
python3 -m http.server 8010 --bind 127.0.0.1
```

Abra:

```text
http://127.0.0.1:8010/
```

Para publicar no GitHub Pages, use a raiz do repositório como origem do Pages.
O arquivo `.nojekyll` já está na raiz para servir os arquivos estáticos
literalmente.

`site_data/votos.jsonl` deve ser versionado no Git: ele é o índice estático do
site. Os arquivos brutos e o índice privado (com o nome do autuado) ficam com o
extrator, fora deste repositório.

Há também uma API em FastAPI (`api/`), que serve o site e faz a busca via SQLite
FTS5 num índice público gerado do JSONL mascarado (`python -m api.indice`). Rode
com `python -m api`; o site do GitHub Pages não depende dela.

## IA Do Site (`treinar_ia.py`)

O site tem funções de IA que rodam inteiramente no navegador, sem servidor e sem
API externa:

- **Casos semelhantes**: ao abrir uma decisão, mostra as cinco mais parecidas e o
  resultado de cada uma.
- **Busca por significado**: modo `Significado (IA)` do seletor de busca. A consulta
  é descrita em linguagem comum e o site indica também a infração mais provável.
- **Legislação**: `Significado (IA)` no modo Legislação acha os artigos vigentes
  pelo fato descrito, e cada artigo aberto mostra os **artigos semelhantes** e em
  quantas decisões do acervo ele é citado.

O modelo é uma rede neural pequena, treinada do zero só com o acervo:

```text
texto -> TF-IDF -> camada de 128 dimensões -> infração do auto (gabarito do SIF)
```

A camada do meio é um espaço em que decisões sobre a mesma infração ficam
próximas; é ela que alimenta as duas funções. O treino é feito em NumPy puro
(entropia cruzada + Adam), leva cerca de um minuto e é determinístico.

```bash
python3 -u treinar_ia.py                  # avalia e gera site_data/ia/
python3 -u treinar_ia.py --sem-avaliacao  # só regenera o modelo
```

Antes de gerar o modelo final, o script treina em 80% das decisões rotuladas e
mede nas 20% restantes. Na última execução (1.802 decisões de teste, 204 infrações):

| Métrica | Resultado |
|---|---|
| Casos semelhantes com a mesma infração (precisão@5) | 81% (ao acaso: 4%) |
| Acerto da infração a partir do texto da decisão | 86% |
| Busca a partir do relato do fiscal (MRR@10) | 0,60 |

Os números ficam em `site_data/ia/modelo.json` e aparecem em
`site_publico/ia.html`, a página que explica a função para quem usa o site.

Na legislação, cada artigo vigente entra no mesmo espaço de 128 dimensões pelo
próprio texto, somado à média das decisões cujos autos o citam no "dispositivo legal
transgredido" (`LEI 9725/09 - ART. 31, DECRETO 13842/10, ARTS. 84...`, lido por
`api/citacoes.py`). Assim o artigo fica perto das infrações em que é aplicado. O teste
usa as mesmas decisões fora do treino: a partir do texto de cada uma, o artigo citado
no auto aparece entre os cinco primeiros?

| Consulta (decisões fora do treino) | Só palavras | Modelo, texto do artigo | Modelo + citações |
|---|---|---|---|
| Relato do fiscal (1.185 consultas) | 17% | 46% | 65% (MRR@10 0,51) |
| Descrição da infração no auto (1.795) | 89% | 90% | 98% (MRR@10 0,87) |

A coluna do meio foi medida durante o desenvolvimento, com a redação revogada ainda junto.
Misturar a busca por palavras à do modelo não melhorou o resultado. A redação
revogada fica fora da IA. Os arquivos são `legislacao.json` (ids e citações),
`legislacao_docs.bin` e `legislacao_vizinhos.bin` (510 KB no total).

Arquivos gerados em `site_data/ia/` (6 MB, pesos compactados em 8 bits):
`modelo.json`, `termos.bin`, `docs.bin`, `vizinhos.bin`, `resultados.bin` e
`classificador.bin`. O navegador só baixa os maiores quando alguém usa a busca
por significado. O código do navegador está em `site_publico/ia.js`; o
tokenizador de lá precisa continuar idêntico ao de `treinar_ia.py`.

O `atualizar_tudo.sh` retreina o modelo a cada atualização: é assim que ele passa
a conhecer as decisões novas. Ele não aprende com as buscas dos visitantes.

## Atualização Completa (`atualizar_tudo.sh`)

`atualizar_tudo.sh` roda primeiro o `atualizar.sh` do extrator, que traz as decisões novas
do Drive e grava os JSONL e o marco aqui. Depois baixa o Entendimento das Juntas, retreina
a IA do site, regera o índice público da API e publica (`git add` + `commit` + `push`) as
mudanças em `site_data/` e `marco_atualizacao.json`:

```bash
./atualizar_tudo.sh
```

O extrator fica em `../jurisprudencia-extrator` (ou onde `EXTRATOR_DIR` indicar), com as
credenciais dele (`credentials.json`, `token.json` e o `.env` com o login da fonte de autos);
veja o [README do extrator](https://github.com/sauliiin/jurisprudencia-extrator#como-rodar).
Se não houver nada novo desde a última execução, o script não cria commit.

Para acompanhar o progresso localmente enquanto ele roda em segundo plano:

```bash
tail -f atualizar_tudo.log
```
