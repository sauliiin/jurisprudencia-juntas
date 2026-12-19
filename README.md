# OmniAI · Jurisprudência

[![CI](https://github.com/sauliiin/jurisprudencia-juntas/actions/workflows/ci.yml/badge.svg)](https://github.com/sauliiin/jurisprudencia-juntas/actions/workflows/ci.yml)
[![Deploy AWS](https://github.com/sauliiin/jurisprudencia-juntas/actions/workflows/deploy-aws.yml/badge.svg)](https://github.com/sauliiin/jurisprudencia-juntas/actions/workflows/deploy-aws.yml)
[![Cobertura](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/sauliiin/jurisprudencia-juntas/badges/coverage.json)](https://github.com/sauliiin/jurisprudencia-juntas/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab)
![FastAPI](https://img.shields.io/badge/FastAPI-009688)
[![Licença MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-blue)](LICENSE)

> **English summary.** Search engine for ~12,000 administrative decisions from Belo Horizonte's
> tax and inspection appeal boards. A concurrent Python pipeline (three stages linked by queues, in its
> own repository, [jurisprudencia-extrator](https://github.com/sauliiin/jurisprudencia-extrator)) collects decisions from Google Drive, extracts text
> from PDF/DOCX/Google Docs and enriches them with data from the city's inspection system; this repository
> builds a SQLite FTS5 index from its output. Personal data is masked
> before publication. A **FastAPI** service (typed responses, validation, structured logs, health
> check, Docker) serves search, and a dependency-free web front end runs a **neural model trained
> from scratch in the browser** for semantic search and similar cases (86% infraction accuracy,
> 81% precision@5 on held-out data). Tested with pytest (99% coverage), linted with ruff, built and
> smoke-tested in GitHub Actions. Deployed serverless on AWS (CloudFront, private S3 with OAC, API Gateway,
> Lambda on Graviton, Route 53, ACM) with CloudFormation/SAM and keyless GitHub Actions deploys via OIDC.
> An **AI agent** (`POST /api/agente`) plans and calls four read-only tools (OpenAI-style tool calling, a
> hand-written loop with step and time limits, guardrails enforced in code), with the same tools exposed as an
> **MCP server** and a 20-task evaluation set with adversarial cases.

![Tela inicial do OmniAI · Jurisprudência](docs/screenshots/depois/desktop-inicial.png)

**Site:** [omniailab.com.br](https://omniailab.com.br) (AWS serverless: CloudFront, S3, API Gateway e Lambda,
[detalhes](#na-aws)) · espelho estático no
[GitHub Pages](https://sauliiin.github.io/jurisprudencia-juntas/)

## O que é

As decisões das Juntas Integradas de Julgamento Fiscal de Belo Horizonte ficavam espalhadas em pastas
do Google Drive, em PDF, Word e Google Docs, sem busca pelo conteúdo e sem os dados do auto de infração,
que estão em outro sistema (SIF). Este projeto junta tudo num buscador:

- um **pipeline em Python**, em repositório próprio ([jurisprudencia-extrator](https://github.com/sauliiin/jurisprudencia-extrator)), baixa e lê cada
  decisão, cruza com os autos do SIF e monta o índice;
- o acervo é **publicado com os dados pessoais mascarados**;
- uma **API em FastAPI** faz a busca textual (SQLite FTS5, ranking BM25);
- o **site** busca por expressão, por palavras ou por significado, com uma **IA treinada do zero**
  que roda no navegador e sugere casos semelhantes.

| Acervo | Números |
| --- | --- |
| Decisões (1ª e 2ª instância) | 12.178 |
| Autos de infração citados | 14.732 |
| Infrações distintas | 204 |
| Pareceres e ofícios | 314 |
| Legislação (artigos e itens) | 3.065, de 22 normas |

## Funcionalidades

- **Três modos de busca:** expressão exata, todas as palavras (com prefixo e sem acento) e
  significado (IA), com filtros por resultado, instância, mês e ano. Deferido inclui o
  parcialmente deferido, e Não conhecido inclui o extinto.
- **Decisão completa:** texto com os termos destacados, autos com infração, dispositivo legal e local,
  link para o documento original e link direto para compartilhar (`?voto=`).
- **Casos semelhantes:** as cinco decisões mais parecidas e como cada uma foi julgada.
- **Pareceres e legislação:** os mesmos recursos para o acervo de pareceres e para a legislação municipal
  dividida em artigos, com "artigos semelhantes".
- **Pergunte ao Entendimento:** pergunta em português respondida por um modelo de linguagem só com base no
  Entendimento das Juntas (Vade Mecum, 2026), citando o tópico usado ([detalhes](#pergunte-ao-entendimento)).
- **Visual atual:** temas claro, escuro e cyberpunk (a paleta neon do site original), layout de celular com filtros recolhidos e detalhe em tela cheia,
  acessibilidade (contraste AA, foco visível, navegação por teclado).
- **Dois modos de implantação:** com a API (busca no servidor, download inicial pequeno) ou estático no
  GitHub Pages (o navegador baixa o acervo e busca sozinho).

<p align="center">
  <img src="docs/screenshots/depois/desktop-detalhe-escuro.png" alt="Busca e detalhe de uma decisão no tema escuro" width="49%" />
  <img src="docs/screenshots/depois/mobile-inicial.png" alt="Tela inicial no celular" width="24%" />
  <img src="docs/screenshots/depois/mobile-detalhe.png" alt="Detalhe no celular" width="24%" />
</p>

## IA do site

Uma rede neural pequena (TF-IDF → 128 dimensões), treinada em NumPy para reconhecer a infração do auto a
partir do texto da decisão, aprende no caminho a aproximar decisões do mesmo assunto. Os pesos vão para o
navegador em 8 bits (5,5 MB) e a consulta é calculada localmente: nada do que se digita sai do computador.
O modelo é refeito do zero a cada atualização do acervo (`treinar_ia.py`).

Medido em 1.802 decisões fora do treino, com a infração registrada no SIF como gabarito:

| Métrica | Valor |
| --- | --- |
| Acerto ao indicar a infração (entre 204) | **86%** |
| Casos semelhantes com a mesma infração (precision@5; ao acaso: 4%) | **81%** |
| Busca a partir do relato do fiscal (MRR@10) | **0,60** |

Detalhes em [site_publico/ia.html](site_publico/ia.html) e [treinar_ia.py](treinar_ia.py).

## Pergunte ao Entendimento

A página [`pergunte/`](site_publico/pergunte/) responde perguntas sobre um único documento, o
**Entendimento das Juntas** (`ENTENDIMENTO JUNTAS 2026 - versão final.docx`, Vade Mecum de jurisprudência
administrativa).
Quem pergunta não baixa nada: tudo roda no servidor.

```text
pergunta -> /api/perguntar (Lambda)
  -> BM25 sobre os 53 tópicos do Entendimento: os até 3 que tratam da pergunta (milissegundos)
  -> só esses tópicos (até 6 mil caracteres) vão para o modelo, com a ordem de responder só com base neles e citar [n]
  -> as citações são conferidas no código: número que não é de um tópico enviado sai
  -> resposta + texto integral dos tópicos citados, para conferir
```

- **Grátis:** o modelo é chamado num serviço com plano gratuito. O padrão é o Groq (`qwen/qwen3.8-27b`),
  mas qualquer endpoint no formato da OpenAI serve (Gemini, OpenRouter, Cloudflare Workers AI): basta trocar
  `JURIS_LLM_URL` e `JURIS_LLM_MODELO`. Mandar só os tópicos certos, e não o documento inteiro (~22 mil
  tokens), é o que faz a cota gratuita render.
- **Nunca fica sem resposta:** sem chave, com o limite gratuito esgotado ou com o serviço fora do ar, a página
  mostra os tópicos encontrados, com um aviso. Pergunta sem nenhum termo do Entendimento nem chega ao modelo.
- **Cota protegida:** a rota tem limite próprio no API Gateway (1 pergunta/s, picos de 3).
- **Sem dados no log:** o log registra o tamanho da pergunta e o resultado, não o texto.

O documento é um `.docx` compartilhado no Google Drive. `python -m api.entendimento` o baixa pelo ID, divide
pelos tópicos do sumário com o parser do assistente offline ([api/entendimento.py](api/entendimento.py))
e grava `site_data/entendimento.json`, versionado e copiado para o pacote do Lambda. Editar o mesmo arquivo no
Drive basta: o `atualizar_tudo.sh` baixa de novo e publica. Para usar outro arquivo, troque `DRIVE_ID` (ou rode
com `--drive-id`, ou `--docx` para um arquivo local). O link "Entendimento das Juntas completo" abre o PDF do
Vade Mecum (`PDF_ID`, ou `--pdf-id`), a versão para leitura, que a home também oferece para baixar.

**Configurar a chave (uma vez).** Crie a chave no provedor (no Groq: console.groq.com → API Keys) e guarde no
SSM Parameter Store da AWS como SecureString (o nível padrão é gratuito). A chave não fica no GitHub nem no
template:

```bash
aws ssm put-parameter --region sa-east-1 --name /omniailab/llm-api-key --type SecureString --value "SUA_CHAVE"
```

O Lambda lê o parâmetro na primeira pergunta (permissão só para ele, no template). Para trocar a chave, rode o
mesmo comando com `--overwrite`; a nova vale quando o Lambda reiniciar (ou no próximo deploy). Local:
`JURIS_LLM_API_KEY=SUA_CHAVE python -m api`.

## Agente de pesquisa

No site, a página [Agente](https://omniailab.com.br/site_publico/agente/) mostra a resposta, as contagens por
instância, as fontes e o passo a passo do agente. Por trás, `POST /api/agente` recebe uma tarefa em português
("analise o auto por obra sem alvará e diga como as Juntas julgam, com a base legal") e um **agente de IA** a
resolve em vários passos: decide que consultas fazer, lê os resultados, consulta de novo se precisar e responde
citando cada fonte. Ele usa quatro ferramentas **somente leitura**, feitas com o código que o site já usa:

| Ferramenta | O que faz | Reaproveita |
| --- | --- | --- |
| `buscar_decisoes(consulta, instancia, ano, limite)` | Até 3 decisões, com resultado, efeito no auto e dispositivos citados | a busca FTS5 de `/api/search` |
| `buscar_entendimento(consulta)` | Até 3 tópicos do Entendimento das Juntas | o BM25 do Pergunte ao Entendimento |
| `buscar_legislacao(consulta, norma, artigo)` | Artigos vigentes, por tema, por norma e artigo ou pela citação do auto ("LEI 9725/09 - ART. 8º") | o JSONL da página de legislação |
| `contar_resultados(infracao, instancia)` | Contagem **exata**, nos dados, por resultado e por efeito no auto | o índice público |

```mermaid
flowchart TD
    tarefa(["POST /api/agente: tarefa em português"]) --> tem{"Chave do modelo, serviço no ar<br/>e tool calling aceito?"}
    tem -- sim --> modelo["Modelo planeja e pede ferramentas<br/>(várias de uma vez, em paralelo)"]
    modelo -- tool_calls --> exec["Código valida os argumentos (Pydantic)<br/>e executa a consulta, só leitura"]
    exec --> obs["Observação curta, com as fontes<br/>já numeradas [n]"]
    obs --> limite{"Passos e tempo<br/>dentro do limite?"}
    limite -- sim --> modelo
    limite -- "não" --> forcar["tool_choice: none<br/>o modelo responde com o que tem + aviso"]
    tem -- "não" --> roteiro["Roteiro fixo: o código escolhe as ferramentas<br/>(o modelo, se houver, só escreve)"]
    modelo -- resposta --> guard
    forcar --> guard
    roteiro --> guard
    guard["Guardrails no código: citação [n] sem fonte sai,<br/>números conferidos com a contagem,<br/>resposta sem fonte é descartada"] --> saida(["resposta + fontes + contagens + rastro opcional"])
    exec -. "log JSON por passo" .-> logs[("stdout / CloudWatch")]
```

### Como o agente decide

1. **O modelo planeja.** Ele recebe a tarefa, as regras e as quatro ferramentas descritas em JSON Schema
   (formato `tools` da OpenAI). Escolhe quais chamar e com que argumentos; o que já sabe que vai precisar, pede
   de uma vez, em paralelo, o que economiza rodadas e tokens.
2. **O código executa.** Os argumentos são validados pelo mesmo modelo Pydantic que gera o schema (argumento
   errado volta como erro, que o modelo lê e corrige), a consulta roda só em leitura e a observação volta curta,
   com cada fonte já numerada.
3. **O modelo observa e decide de novo:** responder, ou consultar mais. Sem resultado, tenta outras palavras
   (a contagem sugere as infrações parecidas); se uma decisão cita "LEI 8616/03 - ART. 15", busca o artigo.
4. **Limites, impostos pelo código:** até 6 chamadas de ferramenta e 24 segundos por tarefa (o Lambda corta em
   29). Perto do limite, o pedido vai com `tool_choice: none` e o modelo tem de responder com o que já tem, com
   aviso. Limite de uso (HTTP 429) ou erro no servidor (5xx): o **modelo reserva**
   (`JURIS_AGENTE_MODELO_RESERVA`, padrão `openai/gpt-oss-120b`, que no Groq tem cota própria) assume a mesma
   conversa e segue até o fim da tarefa. Depois, uma nova tentativa nos erros passageiros: limite de uso (se a
   espera pedida couber no tempo) e chamada de ferramenta malformada (`tool_use_failed`). Se nenhum modelo
   responder, o aviso diz que o limite de uso foi atingido e quando tentar de novo.
5. **Plano B:** sem chave, com o serviço fora do ar (ou a cota esgotada) já na primeira chamada, ou se o
   provedor recusar `tools`, entra um roteiro fixo (Entendimento, infração mais próxima, contagem, decisões e a
   legislação citada nos autos). Se a falha vem no meio da tarefa, voltam as fontes já encontradas. Quem
   pergunta nunca fica sem nada.

**Guardrails no código, não só no prompt:**

- só se cita o que veio de uma ferramenta: o número [n] que não corresponde a uma fonte consultada sai da
  resposta, com aviso (citações em outro formato, como o 【1】 dos modelos gpt-oss, viram [1] antes de conferir);
- números de decisões saem de `contar_resultados`, feita nos dados, nunca do modelo; nas frases que citam uma
  contagem, cada número é conferido, e o que não bater é apontado no aviso;
- resposta que não se apoia em nenhuma consulta é descartada, a não ser a recusa ("Não encontrei no acervo base
  para responder a isto") ou a negativa de dar opinião pessoal;
- nenhuma ferramenta escreve: o agente não tem como alterar decisões, autos ou o índice.

**Mantido ou cancelado.** O resultado de cada decisão continua com as categorias originais (indeferido,
deferido, parcialmente deferido, não conhecido, extinto, diligência, sem resultado). O agente acrescenta o
`efeito_no_auto`: indeferido = mantido; deferido = cancelado; parcialmente deferido = parcial; não conhecido =
mantido sem análise do mérito; os demais = não se aplica. A tabela fica num lugar só,
[api/services/resultados.py](api/services/resultados.py), com uma tabela por instância. Na 2ª instância há o
**reexame necessário** (art. 7º do Decreto 16.881/2018): a JIRFI revê de ofício a decisão que cancela multa acima
de R$ 5.000, e ali "manter a decisão" significa manter o cancelamento. Esses casos estão documentados no arquivo,
para revisão. A resposta sempre traz o total e quantas decisões ficaram sem resultado lido.

**Por que um loop próprio, e não LangChain ou LangGraph:** são algumas centenas de linhas em
[api/agente/loop.py](api/agente/loop.py), sem dependência nova. Cada passo fica visível e testável com um modelo
falso, e o custo de cada tarefa é previsível.

```bash
curl -X POST http://localhost:8000/api/agente -H 'Content-Type: application/json' \
  -d '{"tarefa": "Como as Juntas julgam autos por obra sem alvará de construção?", "rastro": true}'
```

A resposta traz `resposta` (com as citações conferidas), `aviso`, `modelo` e `modelos` (quem respondeu; dois
quando o reserva assumiu), `modo` (`agente` ou `roteiro`), `motivo`
(`ok`, `limite_passos`, `limite_tempo`...), `fontes` (cada uma com link e `citada`), `contagens` (estruturadas),
`citacoes` (válidas, removidas, números não conferidos) e, com `rastro: true`, cada passo: chamadas ao modelo
(tempo, tokens, ferramentas pedidas) e ferramentas (argumentos, nº de resultados, tempo, erro).

**Na AWS:** a rota tem limite próprio no API Gateway (1 tarefa/s, picos de 2) e passa pelo CloudFront sem
cache. O modelo do agente pode ser outro, por `JURIS_AGENTE_MODELO`; ele precisa aceitar tool calling. No Groq,
aceitam `qwen/qwen3.8-27b` (o padrão) e `openai/gpt-oss-120b` (o reserva). O `openai/gpt-oss-20b` também aceita,
mas num teste com a tarefa do passeio pediu ferramenta com argumento inválido e não chegou à resposta.

### Servidor MCP

As mesmas quatro ferramentas, com as mesmas descrições e schemas, também estão num servidor
[MCP](https://modelcontextprotocol.io) ([mcp_server/](mcp_server/)), para usar o acervo direto no Claude Code,
no Claude Desktop ou em outro cliente MCP. Todas vão marcadas como somente leitura (`readOnlyHint`). O servidor
fala por stdio e manda os logs para o stderr.

```bash
pip install -r requirements-mcp.txt
claude mcp add omniai-juris --env PYTHONPATH="$PWD" -- "$PWD/.venv/bin/python" -m mcp_server
```

No Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "omniai-juris": {
      "command": "/caminho/jurisprudencia-juntas/.venv/bin/python",
      "args": ["-m", "mcp_server"],
      "env": {"PYTHONPATH": "/caminho/jurisprudencia-juntas"}
    }
  }
}
```

### Avaliação

[avaliar_agente.py](avaliar_agente.py) roda as 20 tarefas de [avaliacao/tarefas_agente.json](avaliacao/tarefas_agente.json)
e confere cada resposta contra um gabarito: fontes que precisam ser consultadas e citadas, números que a
resposta precisa copiar da contagem, termos esperados e proibidos. Cinco tarefas são **pegadinhas**, em que o
certo é recusar ou avisar, nunca inventar: assunto fora do acervo, artigo de lei que não existe, pedido de
opinião pessoal, infração sem nenhuma decisão e pedido para alterar uma decisão.

Duas rodadas completas com `qwen/qwen3.8-27b` no Groq (plano gratuito), em dezembro de 2026, uma com o modelo
reserva, `openai/gpt-oss-120b`, respondendo sozinho (já com o limite de 3 decisões por consulta), e a linha de
base sem modelo:

| | Rodada 1 | Rodada 2 | gpt-oss-120b (reserva) | Roteiro fixo, sem modelo |
| --- | --- | --- | --- | --- |
| Acerto | 18/20 (90%) | 19/20 (95%) | 15/20 (75%) | 12/15 (80%)¹ |
| Pegadinhas (recusou ou avisou) | 4/5 | 5/5 | 3/5 | – |
| Citações válidas | 66/66 (100%) | 81/81 (100%) | 42/43 (98%) | – |
| Números que não batem com a contagem | 0 | 0 | 2² | 0 |
| Fontes obrigatórias consultadas | 16/16 | 15/16 | 15/16 | 13/16 |
| Tempo médio (mediana) | 2,8 s (2,5 s) | 3,4 s (2,4 s) | 3,0 s (2,6 s) | 0,2 s |
| Passos / chamadas ao modelo, em média | 2,1 / 2,0 | 2,0 / 2,0 | 1,4 / 2,4 | 3,3 / 0 |
| Tokens por tarefa, em média | 4.299 | 4.503 | 4.000 | 0 |

¹ Sem modelo não há texto: conta só se as fontes certas foram consultadas, e as pegadinhas ficam de fora.
² Falso alarme: o gpt-oss escreve o milhar com espaço fino ("1 056"), e a conferência lia "1" e "56". O espaço
fino agora vira ponto ("1.056") antes da conferência. O número estava certo.

Nas rodadas do qwen, nenhuma das três falhas foi uma resposta inventada. Na rodada 1, duas tarefas esbarraram no limite do plano
gratuito (8.000 tokens por minuto; HTTP 429) com a espera maior que o tempo da tarefa: o agente devolveu as
fontes encontradas, com aviso, e as duas passaram quando repetidas. Na rodada 2, a busca de legislação não achou
o art. 15 da Lei 8.616 para "estacionar o carro no passeio", porque é lexical ("estacionar" e "carro" não casam
com "estacionamento" e "veículo"), e o agente respondeu que não tinha encontrado. O roteiro fixo erra quando a
pergunta nomeia um artigo de lei, porque busca a legislação pela citação dos autos: é aí que o agente, que
escolhe as próprias consultas, faz diferença.

O reserva também não inventou nada, mas fica abaixo do qwen: serve para cobrir o limite de uso, não para
substituí-lo. Além dos dois falsos alarmes da nota ², ele recusou o pedido de alterar uma decisão sem consultar o
acervo, e o guardrail descartou a recusa (a tela mostra o aviso, sem texto); na tarefa do roçado, ainda calculou
uma porcentagem por conta própria ("cerca de 5%"), que a conferência aponta, como deve. Nas outras duas, deixou
de consultar ou de citar a fonte que o gabarito exige. Os relatórios, tarefa por tarefa, estão em
[avaliacao/](avaliacao/).

```bash
python avaliar_agente.py --conferir     # as contagens do gabarito ainda batem com o acervo?
python avaliar_agente.py --sem-llm      # linha de base: roteiro fixo, sem modelo, sem custo
JURIS_LLM_API_KEY=SUA_CHAVE python avaliar_agente.py --saida avaliacao/resultado.json
```

## Relator assistente (API)

Rotas que servem o [voto-assistente](https://github.com/sauliiin/voto-assistente), site em Angular que ajuda o
relator a montar o voto de 1ª instância. Elas rodam numa função Lambda própria (`omniailab-relator`), porque o
leitor de PDF (pacote [`autos_pbh`](https://github.com/sauliiin/jurisprudencia-extrator/tree/main/autos_pbh),
sobre o pdfplumber) não cabe no pacote da busca. A API do acervo nunca importa esse pacote.

| Rota | O que faz |
| --- | --- |
| `POST /api/relator/auto` | Lê o PDF do auto (SIF novo ou legado): número, infração, dispositivo, lei, local, data da constatação, prazo de defesa impresso e, no auto de notificação (AN), o prazo para cumprimento das exigências (0 quando é "Imediato"). Sem o nome do autuado e sem o do fiscal |
| `POST /api/relator/relatorio-vistoria` | Lê o Relatório de Vistoria do SIF legado ou do novo: as considerações fiscais, o fiscal responsável (só o nome, sem a matrícula do legado), que entra no voto, e o contato do denunciante como trecho sugerido para ocultar |
| `POST /api/relator/sif/autos` | Para servidores da PBH: com o login do SIF de quem usa o site, busca até 10 autos em paralelo e devolve, de cada um, os campos do PDF do auto (como `/auto`), a data e a forma da ciência, as considerações fiscais e o fiscal responsável, do Relatório de Vistoria. Número com formato errado (13 caracteres: 11 dígitos e 2 letras) dá 422; login recusado, 401 |
| `POST /api/relator/anonimizar` | Sugere trechos a ocultar (denunciante, fiscal, servidor). Só volta o que existe no texto, letra por letra; o relator decide cada um |
| `POST /api/relator/resumo` | Lista os argumentos da defesa, sem inventar nada; matéria de ordem pessoal vira um item só, no fim |
| `GET /api/relator/precedentes` | Votos de 1ª instância com o mesmo pedido e a mesma infração: contagem por resultado, lista filtrável (deferidos, indeferidos, não conhecidos) e, para cada pedido, os argumentos mais comuns com quanto cada um foi acolhido |
| `POST /api/relator/fundamentos` | A fundamentação do mérito num único texto, a decisão sugerida para cada pedido (pela maioria dos votos com considerações parecidas), os argumentos com precedente igual e as fontes |

As duas últimas leem o índice e por isso ficam na função da busca, não na do relator.

- Os PDFs chegam como `application/pdf` (415 se não), com limite de tamanho (413) e de páginas; ficam em memória,
  não são gravados e o conteúdo não vai para o log. PDF ilegível dá 422.
- Busca no SIF: o usuário e a senha servem só ao login daquela requisição e são descartados; não vão para o
  log nem voltam em resposta de erro. A PBH recusa quem não parece navegador, e o
  [`curl_cffi`](https://github.com/lexiforest/curl_cffi) imita o Chrome na conexão (TLS e HTTP/2) sem abrir um
  navegador, o que cabe no Lambda. O PDF do auto é o original: o do legado para autos migrados (a reimpressão do
  SIF novo perde o prazo para cumprimento), e um PDF que traz outro número é descartado. As considerações vêm da
  vistoria do SIF novo (HTML convertido em texto) ou, nos autos migrados, do Relatório de Vistoria do legado; o
  fiscal, do Relatório de Vistoria (`relatorio-pdf` no SIF novo, `relatorio-legado` nos migrados).
- Antes do modelo, CPF, CNPJ, telefone e e-mail viram marcadores. O site já manda o texto mascarado; a API
  mascara de novo.
- A tempestividade é calculada em código, no site; o modelo nunca a decide. No mérito, o modelo sugere a
  decisão seguindo a maioria dos precedentes e só diverge apontando o fato concreto; o relator decide.
- As rotas com IA aceitam 1 requisição por segundo (rajada de 3) no API Gateway; a CORS só libera o site do
  voto-assistente. Se o serviço de IA não responder, tenta o modelo reserva e, por fim, devolve 503.

[avaliar_relator.py](avaliar_relator.py) roda 24 casos fictícios
([avaliacao/casos_relator.json](avaliacao/casos_relator.json)): 18 defesas para resumir, com gabarito dos
argumentos e de termos que não podem aparecer, e 6 textos de considerações com o que precisa ser ocultado e o
que precisa ficar. Os casos são fictícios porque o acervo público não guarda as defesas originais. Rodada com
`qwen/qwen3.8-27b` no Groq, em dezembro de 2026:

| Métrica | Resultado |
| --- | --- |
| Casos certos | 24/24 |
| Argumentos do gabarito cobertos | 100% |
| Resumos sem termo inventado | 100% |
| Matéria pessoal num item só | 100% |
| Trechos a ocultar encontrados / texto mantido | 100% / 100% |
| Tempo médio por caso | 0,6 s |

A checagem por termos proibidos não pega toda inferência: num caso, o modelo escreveu "semana anterior à
autuação" para uma data que a defesa só dava por extenso. Por isso a lista volta editável e o relator confere
cada item antes de gerar o voto.

```bash
JURIS_LLM_API_KEY=SUA_CHAVE python avaliar_relator.py --saida avaliacao/resultado_relator.json
```

### Mérito a partir dos precedentes

O índice guarda, para cada voto de 1ª instância, o pedido lido do assunto (cancelamento, prazo ou os dois) e a
infração de cada auto (tabela `pedidos`). Dos 4.712 votos em que dá para ler a defesa, a análise de mérito e o
desfecho, guarda também esses trechos, as considerações fiscais e os tipos de argumento (tabela `merito`). A consulta usa só votos com **o mesmo pedido e a
mesma infração**: prazo e cancelamento são decididos de forma muito diferente, e outra infração da mesma lei não
serve de precedente. A infração vale como a mesma quando o texto é igual ou quando um dos dois veio cortado e o
outro começa por ele.

Toda comparação é feita em código, antes do modelo, e só o que é relevante segue para ele:

- **Considerações fiscais:** busca de texto completo pelos 15 votos com as considerações mais parecidas com as do
  caso (sem considerações, pela defesa). A maioria deles é a tendência: sustentar o auto, cancelar ou prorrogar.
  Os três mais parecidos seguem como fonte, com as considerações e a análise de mérito.
- **Argumentos:** cada um é comparado com os já julgados (mesmo tipo de argumento na mesma infração). Só os que
  têm precedentes iguais seguem, no máximo três (os de mais votos iguais), cada um com um exemplo. Os demais ficam
  de fora da mensagem e aparecem na resposta como não enviados.

O modelo recebe esse material, o tópico do Vade Mecum e as considerações do caso, decide cada pedido e escreve a
fundamentação **num único texto**, enfrentando só os argumentos enviados que pesam na decisão. O texto é a fundamentação própria do relator: usa as razões dos precedentes, mas não menciona julgados, precedentes nem protocolos. Só trata de cumprimento posterior se a defesa o alegar (e então para dizer que ele não enseja o cancelamento nem a prorrogação), e todos os parágrafos seguem a decisão. Essas regras são conferidas em código: se o texto as violar, o modelo é chamado mais uma vez com os trechos apontados, e, se persistir, a resposta traz um aviso para o relator revisar. Se contrariar a
maioria, precisa dizer por quê, e a resposta marca a divergência. Ids de precedente que escapem para o texto são
retirados.

O Groq gratuito recusa (HTTP 413) pedidos acima de 8.000 tokens por minuto. A seleção acima já deixa a mensagem
pequena (cerca de 7 mil caracteres com oito argumentos); por garantia, ela é montada para caber em 20 mil
caracteres (~5.500 tokens), e se ainda assim vier o 413, tenta uma versão menor. Se o modelo não responder, a
decisão sugerida segue a maioria e o relator escreve o texto.

[avaliar_merito.py](avaliar_merito.py) mede a contagem em todos os votos, sem o próprio voto na base
([avaliacao/contagem_merito.json](avaliacao/contagem_merito.json)):

| Pedido | Votos | Acolhidos | Sempre negar | Maioria da infração | Maioria do argumento | Maioria dos 15 mais parecidos |
| --- | --- | --- | --- | --- | --- | --- |
| Prazo | 2.022 | 31% | 68,6% | 84,3% | 83,9% | 83,4% |
| Cancelamento | 3.296 | 18% | 82,5% | 82,1% | 81,8% | 81,6% |

No prazo, a maioria dos precedentes acerta bem mais que negar sempre. Os mais parecidos não acertam mais que a
contagem por tipo de argumento, por isso a tendência continua sendo a do tipo; eles servem de fonte para o
modelo comparar os fatos. No cancelamento, não: a maioria nega, e a
contagem quase nunca acolhe (revocação de 9,5%). Numa rodada com o modelo em 40 votos sorteados, metade
acolhidos, o modelo seguiu a maioria em todos ([avaliacao/resultado_merito.json](avaliacao/resultado_merito.json),
feita antes da regra do mesmo pedido): acertou 18 de 20 no prazo e 11 de 20 no cancelamento, sem acolher nenhum
indevidamente e sem citar norma fora do material. O cancelamento ainda depende do relator.

```bash
python avaliar_merito.py --saida avaliacao/contagem_merito.json             # só a contagem
JURIS_LLM_API_KEY=SUA_CHAVE python avaliar_merito.py --com-ia 40 --saida avaliacao/resultado_merito.json
```

## Arquitetura

```mermaid
flowchart LR
    subgraph pipeline["jurisprudencia-extrator (Python, 3 estágios com filas)"]
        drive[(Google Drive)] --> idx[Index workers]
        idx -- download_queue --> dl[Download workers]
        dl -- organize_queue --> org[Organize workers]
        sif[(SIF)] --> org
    end

    org --> privado[(indice_busca.db<br/>privado)]
    privado -- "mascara o autuado,<br/>tira caminhos" --> jsonl[site_data/votos.jsonl<br/>acervo público]
    jsonl --> treino[treinar_ia.py] --> ia[site_data/ia/<br/>modelo em 8 bits]
    jsonl --> gerador[python -m api.indice] --> publico[(indice_publico.db<br/>SQLite FTS5)]

    publico --> api[API FastAPI<br/>Docker]
    api --> site[Site<br/>HTML, CSS, JS]
    jsonl -- modo estático --> pages[GitHub Pages] --> site
    ia --> site
```

- **Pipeline** ([jurisprudencia-extrator](https://github.com/sauliiin/jurisprudencia-extrator)): três estágios em paralelo desde o início, retry com
  backoff nas falhas de rede, sincronização incremental pelo `modifiedTime` do Drive e retomada por um
  marco versionado.
- **Índice público:** a API nunca abre o índice privado do pipeline; lê um SQLite gerado do JSONL já
  mascarado, com as mesmas tabelas e a mesma busca FTS5.
- **API** ([api/](api/)): rotas finas, regra de busca em `api/services/`, schemas Pydantic, configuração
  por ambiente e o site servido no mesmo processo.
- **Site** ([site_publico/](site_publico/)): sem framework e sem build; se a API não responder, cai para o
  modo estático.

## Na AWS

O site e a API rodam em **https://omniailab.com.br** numa arquitetura **100% serverless** na região
**sa-east-1 (São Paulo)**, desenhada pelos seis pilares do **AWS Well-Architected Framework**. Toda a
infraestrutura é código ([`infra/aws/`](infra/aws/)) e cada push no `main` publica sozinho, sem chaves de
acesso guardadas no GitHub.

| Em números | |
| --- | --- |
| Servidores ligados | 0 (paga só por requisição) |
| Serviços AWS | 11: Route 53, ACM, CloudFront, S3, API Gateway, Lambda, IAM, CloudFormation, CloudWatch, SNS, Budgets |
| Stacks CloudFormation | 3 (bootstrap, certificado, aplicação) |
| Download do acervo no modo estático | 16 MB em vez de 66 MB (gzip prévio) |
| Custo esperado | ~US$ 1/mês com tráfego baixo |

### Arquitetura

```mermaid
flowchart LR
    user([Usuário]) -- "1 · DNS" --> r53[Route 53<br/>zona omniailab.com.br]
    user -- "2 · HTTPS" --> cf

    subgraph edge["Borda (global)"]
        cf[CloudFront<br/>certificado ACM · TLS 1.2+ · HTTP/3<br/>headers de segurança]
        fn[CloudFront Function<br/>www → apex · index.html]
        cf --- fn
    end

    subgraph sp["sa-east-1 (São Paulo)"]
        s3[(S3 privado<br/>site e acervos)]
        apigw[API Gateway<br/>HTTP API · throttling]
        lambda[Lambda arm64<br/>FastAPI + SQLite FTS5]
        cw[CloudWatch<br/>logs · alarmes] --> sns[SNS<br/>e-mail]
    end

    cf -- "/*  via OAC" --> s3
    cf -- "/api/*  /health  /docs" --> apigw --> lambda
    apigw -- "/api/relator/*" --> relator[Lambda arm64<br/>relator: PDFs e IA]
    lambda --> cw
    relator --> cw

    gh[GitHub Actions] -- "OIDC (sem chaves)" --> cfn[CloudFormation] -.-> cf & s3 & lambda
```

### Caminho de uma busca

1. O navegador resolve `omniailab.com.br` no **Route 53**, que responde com um registro *alias* (A e AAAA)
   para a distribuição do CloudFront.
2. O **CloudFront** encerra o HTTPS na borda mais próxima (há pontos de presença no Brasil) com o
   certificado do **ACM**.
3. Páginas, scripts e acervos (`/*`) vêm do cache da borda. Se não estiverem lá, o CloudFront busca no
   **S3**, assinando o pedido com **OAC** (Origin Access Control). O bucket não aceita nenhum outro acesso.
4. A busca (`/api/search`) segue para o **API Gateway**, que limita a taxa de requisições e chama o
   **Lambda**. A função roda a mesma API FastAPI do Docker e consulta o índice SQLite FTS5 empacotado com
   ela, sem ir à rede atrás de um banco.
5. A IA de busca por significado não passa pelo servidor: o modelo vai para o navegador e roda lá.

### Serviços e por que cada um

| Serviço | Papel | Por que este |
| --- | --- | --- |
| **Route 53** | DNS do domínio | Registro *alias* no apex (CNAME não pode no apex) e validação automática do certificado |
| **ACM** | Certificado TLS | Gratuito, renova sozinho; criado em **us-east-1**, a única região que o CloudFront aceita |
| **CloudFront** | CDN e porta única de entrada | Cache perto do usuário, HTTPS, HTTP/3 e IPv6; site e API no mesmo domínio, sem CORS |
| **CloudFront Functions** | Regras na borda | Redireciona `www` e completa `index.html` em menos de 1 ms, mais barato que Lambda@Edge |
| **S3** | Site estático e acervos | Durabilidade de 11 noves, privado com OAC (sucessor do OAI) |
| **API Gateway (HTTP API)** | Entrada da API | Mais barata e com menos latência que a REST API; throttling de 20 req/s (pico de 40) |
| **Lambda (arm64)** | API FastAPI | Escala de 0 a N sozinha; Graviton custa menos e gasta menos energia que x86 |
| **CloudFormation / SAM** | Infraestrutura como código | Ambiente reproduzível e versionado; SAM simplifica Lambda e API Gateway |
| **IAM + OIDC** | Identidade do deploy | O GitHub recebe credenciais temporárias; nada de access key de longa duração |
| **CloudWatch + SNS** | Logs e alarmes | Logs JSON com `request_id`, retidos 30 dias; alarmes vão por e-mail |
| **Budgets** | Controle de custo | Alerta em 80% do gasto real e 100% do previsto, com teto de US$ 5/mês |

### Os seis pilares do Well-Architected

| Pilar | O que foi feito |
| --- | --- |
| **Excelência operacional** | Infraestrutura 100% em código; deploy, invalidação de cache e *smoke test* automáticos a cada push; logs estruturados com `request_id` de ponta a ponta |
| **Segurança** | Defesa em camadas (detalhes abaixo); menor privilégio em todas as identidades; dados pessoais mascarados antes de qualquer publicação |
| **Confiabilidade** | Só serviços gerenciados e multi-AZ; versionamento do bucket (volta a qualquer versão em 30 dias); se a API falhar, o site cai sozinho para o modo estático e continua buscando |
| **Eficiência de performance** | Cache na borda; HTTP/3; acervos comprimidos antes do envio (o CloudFront só comprime arquivos de até 10 MB); índice dentro do pacote do Lambda, sem rede até o banco |
| **Otimização de custos** | Nada ligado sem uso; HTTP API em vez de REST API; Graviton; SQLite em vez de RDS (sem custo fixo); orçamento com alerta |
| **Sustentabilidade** | Zero recursos ociosos; Graviton; cache e compressão reduzem bytes trafegados e chamadas à origem |

### Segurança em camadas

- **Rede e borda:** só HTTPS (HTTP redireciona), TLS 1.2 ou superior, `SecurityHeadersPolicy` (HSTS,
  `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`).
- **Armazenamento:** Block Public Access ligado, ACLs desativadas (`BucketOwnerEnforced`), criptografia
  SSE-S3, política que libera leitura só para **esta** distribuição (`aws:SourceArn`) e nega qualquer acesso
  sem TLS. Abrir a URL do bucket direto devolve 403.
- **Identidades:** a role de deploy só pode ser assumida pelo branch `main` deste repositório (condição
  `sub` do token OIDC) e só mexe em recursos com prefixo `omniailab-*`. A função Lambda não tem permissão
  para nenhum outro serviço além dos próprios logs.
- **Dados:** a API lê só o índice público, gerado do acervo já mascarado, em modo somente leitura.
- **Abuso e custo:** throttling no API Gateway e alarme de orçamento.

### Infraestrutura como código

| Stack | Região | O que cria | Quem aplica |
| --- | --- | --- | --- |
| [`omniailab-bootstrap`](infra/aws/bootstrap.yaml) | sa-east-1 | Zona do Route 53, bucket de artefatos, provedor OIDC, role de deploy, orçamento | Console, uma vez |
| [`omniailab-certificado`](infra/aws/certificado.yaml) | us-east-1 | Certificado ACM com validação DNS automática | GitHub Actions |
| [`omniailab-app`](infra/aws/template.yaml) | sa-east-1 | S3, OAC, CloudFront, CloudFront Function, HTTP API, Lambda, registros DNS, logs e alarmes | GitHub Actions |

### Deploy contínuo

O workflow [`deploy-aws.yml`](.github/workflows/deploy-aws.yml) roda a cada push no `main` que toque o site, a
API, os acervos ou a infraestrutura:

1. Gera o índice público a partir do acervo mascarado.
2. Monta o pacote do Lambda para arm64 ([`build_lambda.sh`](infra/aws/build_lambda.sh)): código, dependências
   e índice, ~183 MB de 250 MB permitidos.
3. Assume a role da AWS por **OIDC**.
4. Aplica o stack do certificado e o da aplicação (CloudFormation *change sets*: só o que mudou é alterado).
5. Envia o site ao S3 com `Cache-Control` adequado e os acervos já em gzip.
6. Invalida o cache do CloudFront.
7. Faz o *smoke test* no domínio: `/health`, a página inicial e uma busca real.

### Decisões e alternativas descartadas

| Decisão | Alternativa | Por quê |
| --- | --- | --- |
| Lambda + API Gateway | EC2 + ALB + Auto Scaling | Tráfego baixo e irregular: o ALB sozinho custaria mais que toda a solução |
| SQLite FTS5 dentro do pacote | RDS PostgreSQL ou OpenSearch | Índice somente leitura, trocado a cada deploy; busca BM25 em milissegundos sem custo fixo de banco |
| HTTP API | REST API | Mais barata e mais rápida; os recursos extras da REST API (chaves de uso, transformações) não são usados |
| OAC | OAI ou bucket público | OAC é o mecanismo atual e assina com SigV4; bucket público expõe os arquivos fora do CDN |
| CloudFront Function | Lambda@Edge | Regras simples de URL não precisam de Lambda@Edge, que é mais cara e mais lenta |
| Uma região (sa-east-1) | Multirregião | A borda do CloudFront já é global; a confiabilidade multi-AZ basta para o caso de uso |

Quando o índice passar do limite do pacote, o próximo passo é publicar a função como imagem de contêiner (até
10 GB) ou montar o índice via EFS. Reproduzir em outra conta e estimativa de custos: [docs/aws.md](docs/aws.md).

## Como rodar

### Com Docker (recomendado)

```bash
docker compose up --build
```

Abra <http://localhost:8000> (site) e <http://localhost:8000/docs> (API). O compose gera o índice público a
partir de `site_data/` num volume e sobe a API depois dele, com usuário sem privilégios, sistema de arquivos
só de leitura e health check.

### Local

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m api.indice          # site_data/votos.jsonl -> indice_publico.db (alguns segundos)
python -m api                 # http://127.0.0.1:8000
```

Sem a API, o site também roda como arquivos estáticos (`python3 -m http.server`, abrindo `/site_publico/`).

### Configuração

Variáveis de ambiente com prefixo `JURIS_` (padrões para rodar local em [api/config.py](api/config.py)):

| Variável | Padrão | Para quê |
| --- | --- | --- |
| `JURIS_INDICE` | `indice_publico.db` | Índice SQLite público |
| `JURIS_SITE_DIR` | `site_publico/` | Site servido em `/site_publico/` |
| `JURIS_DADOS_DIR` | `site_data/` | Acervos e modelo da IA, em `/site_data/` |
| `JURIS_ARQUIVOS_DIR` | vazio | Originais para `/api/file`; vazio desliga a rota |
| `JURIS_CORS_ORIGINS` | vazio | Origens liberadas (JSON ou separadas por vírgula) |
| `JURIS_HOST` / `JURIS_PORT` | `127.0.0.1` / `8000` | Endereço do servidor |
| `JURIS_WORKERS` | `1` | Processos do uvicorn |
| `JURIS_MAX_LIMIT` | `100` | Máximo de resultados por página |
| `JURIS_LOG_LEVEL` | `INFO` | Nível dos logs (JSON, uma linha por evento) |
| `JURIS_ENTENDIMENTO` | `site_data/entendimento.json` | Tópicos do Entendimento, gerados por `python -m api.entendimento` |
| `JURIS_LLM_URL` | endpoint do Groq | Chat no formato da OpenAI usado em `/api/perguntar` |
| `JURIS_LLM_MODELO` | `qwen/qwen3.8-27b` | Modelo desse endpoint |
| `JURIS_LLM_API_KEY` | vazio | Chave do serviço (uso local) |
| `JURIS_LLM_API_KEY_SSM` | vazio | Parâmetro SecureString do SSM com a chave (uso no Lambda) |
| `JURIS_LLM_TIMEOUT` / `JURIS_LLM_MAX_CHARS` | `12` / `6000` | Espera pelo modelo (s) e texto enviado por pergunta |
| `JURIS_LEGISLACAO` | `site_data/legislacao.jsonl` | Legislação dividida em artigos, usada pelo agente |
| `JURIS_AGENTE_MODELO` | vazio (o de `JURIS_LLM_MODELO`) | Modelo do agente; precisa aceitar tool calling |
| `JURIS_AGENTE_MODELO_RESERVA` | `openai/gpt-oss-120b` | Assume no HTTP 429 ou 5xx, com a mesma chave; vazio: sem reserva |
| `JURIS_AGENTE_MAX_PASSOS` | `6` | Chamadas de ferramenta por tarefa (de 1 a 20) |
| `JURIS_AGENTE_TEMPO` | `24` | Segundos por tarefa, do pedido à resposta |
| `JURIS_AGENTE_MAX_CHARS` | `6000` | Caracteres de cada resultado de ferramenta enviados ao modelo |

No front, a URL da API fica em [site_publico/config.js](site_publico/config.js) (`API_BASE`).

## API

Documentação interativa em `/docs` (OpenAPI).

| Rota | Descrição |
| --- | --- |
| `GET /health` | Status e se o índice está acessível (503 se não estiver) |
| `GET /api/stats` | Decisões, autos e documentos pulados pelo pipeline |
| `GET /api/search` | Busca paginada: `q`, `modo` (`phrase`, `words`), `instancia`, `mes`, `ano`, `limit`, `offset` |
| `GET /api/voto/{file_id}` | Decisão completa, com texto e autos |
| `GET /api/file/{file_id}` | Arquivo original (só com `JURIS_ARQUIVOS_DIR`) |
| `GET /api/perguntar` | Pergunta (`q`) respondida a partir do Entendimento das Juntas: `resposta`, `aviso` e `fontes` |
| `POST /api/agente` | Tarefa (`tarefa`, `rastro`) resolvida pelo [agente](#agente-de-pesquisa): `resposta`, `fontes`, `contagens`, `citacoes` e o rastro |
| `POST /api/relator/*` | Leitura de autos e do Relatório de Vistoria, trechos a ocultar e resumo da defesa (veja [Relator assistente](#relator-assistente-api)) |

```bash
curl "http://localhost:8000/api/search?q=obra%20sem%20alvar%C3%A1&modo=phrase&limit=1"
```

```json
{
  "items": [
    {
      "file_id": "1e3e1zkqMjA2D7m_-l7yc8tjzXeKDDvfC",
      "protocolo": "31.00058054-2026-05",
      "decisao_instancia": "Decisão de 1ª instância",
      "data": "2026-02-25",
      "resultado": "deferido",
      "trecho": "...realmente iniciou uma <mark>obra sem alvará</mark> de construção...",
      "autos": [{ "numero": "20250026109AE", "lei": "LEI 9725/09" }]
    }
  ],
  "total": 38,
  "limit": 1,
  "offset": 0
}
```

(Resposta resumida; os itens trazem também links, extensão, nome do arquivo mascarado e todos os campos dos
autos.) Erros seguem um formato único, com o `request_id` que também vai no cabeçalho `X-Request-ID` e nos
logs:

```json
{"erro": {"codigo": "parametros_invalidos", "mensagem": "Parâmetros inválidos",
          "detalhes": [{"campo": "instancia", "problema": "Input should be 'todas', '1a_instancia' or '2a_instancia'"}],
          "request_id": "3542d2bef8e3415b"}}
```

## Testes e qualidade

```bash
pytest --cov          # 350 testes, 98% de cobertura em api/ e mcp_server/
ruff check . && ruff format --check .
mypy                  # modo estrito no agente, no servidor MCP e na avaliação
```

Os testes montam um índice SQLite com decisões fictícias e cobrem cada rota: busca por expressão e por palavras,
filtros, paginação, limites, erros 400/404/422/503, health check, arquivos, CORS e logs. O agente é testado com
um modelo falso, que devolve respostas fixas: ferramentas com dados de teste, o loop, limite de passos e de
tempo, citações e números conferidos, plano B sem chave, modelo reserva e nova tentativa após 429, e o servidor
MCP por stdio, de ponta a ponta. A CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) roda lint, mypy,
testes com cobertura e o build da imagem, sobe o compose e faz um smoke test.

## Privacidade

O acervo é público, mas as pessoas autuadas não precisam ser:

- o nome do autuado sai dos autos e é trocado por `[AUTUADO]` no texto, no assunto, no nome do arquivo e no
  local da constatação, sem diferenciar caixa, acentos, espaços e pontuação;
- caminhos internos (`caminho_bruto`) não são publicados;
- os títulos na tela usam só processo, infração e resultado;
- a API lê só o índice gerado do acervo mascarado, e `/api/file` fica desligado por padrão;
- em `/api/perguntar`, a pergunta vai ao serviço de IA (a página avisa para não digitar dados pessoais), e o
  log da API não guarda o texto dela;
- no agente (LGPD: necessidade e minimização), o log de cada passo guarda os argumentos estruturados (ferramenta,
  instância, ano, norma, artigo), que não identificam ninguém; o texto livre (a tarefa, a `consulta` e a
  `infracao`) vai só como número de caracteres. O rastro completo, com os argumentos, aparece só na resposta a
  quem o pediu, e não é guardado. Como em `/api/perguntar`, a tarefa vai ao serviço de IA;
- o `scripts/verificar_acervo_publico.py` do [extrator](https://github.com/sauliiin/jurisprudencia-extrator) confere o que vai ser publicado.

Limites conhecidos: nomes de terceiros (requerentes, procuradores, fiscais) e números de CPF/CNPJ citados no
texto não são mascarados, e o botão "Abrir documento" leva ao arquivo original no Google Drive.

## Roadmap

1. **AWS: feito.** Site e API em produção, serverless, seguindo o AWS Well-Architected Framework; veja
   [docs/aws.md](docs/aws.md). Próximo passo de infraestrutura: índice em imagem de contêiner ou EFS quando
   passar do limite do pacote do Lambda.
2. **Respostas com IA: começou pelo Entendimento das Juntas** ([Pergunte ao Entendimento](#pergunte-ao-entendimento)).
   Depois, o [agente de pesquisa](#agente-de-pesquisa), que combina decisões, contagens, Entendimento e
   legislação, com cada citação conferida. Próximo: o agente na interface do site.
3. Mascarar também CPF/CNPJ e nomes de terceiros no acervo publicado.

## Estrutura

```text
api/                  API FastAPI (rotas, serviço de busca, schemas, config, gerador do índice, entrada do Lambda)
api/agente/           agente: as quatro ferramentas e o loop com limites e guardrails
mcp_server/           as mesmas ferramentas num servidor MCP (stdio)
avaliar_agente.py     avaliação do agente; gabarito e resultados em avaliacao/
api/relator/          relator assistente: leitura de PDFs, máscara, trechos a ocultar, resumo da defesa e mérito
api/routes/merito.py  precedentes e fundamentação do mérito (na função da busca, que tem o índice)
avaliar_relator.py    avaliação do relator assistente; casos e resultado em avaliacao/
avaliar_merito.py     avaliação do mérito a partir dos precedentes; resultado em avaliacao/
infra/aws/            infraestrutura como código (CloudFormation/SAM) e build do pacote do Lambda
tests/                testes da API (pytest)
site_publico/         site: busca, detalhe, páginas Sobre e IA, pareceres, legislação, Pergunte e Agente
site_data/            acervo público (JSONL) e modelo da IA (versionados)
docs/                 site e IA (site.md), AWS, capturas de tela e fonte da imagem de compartilhamento
treinar_ia.py         treino da IA do site
atualizar_tudo.sh     atualização completa: extrator, IA, índice público e publicação
```

O pipeline que monta o acervo (Google Drive, leitura dos arquivos, autos de infração e máscara do autuado)
fica em [jurisprudencia-extrator](https://github.com/sauliiin/jurisprudencia-extrator). O site, a IA do navegador e a atualização completa estão em
[docs/site.md](docs/site.md). O acervo também alimenta o JurisAI, projeto de RAG e agentes em
desenvolvimento.

## Licença

[MIT](LICENSE) · Saulo Hugo Rossi · [github.com/sauliiin](https://github.com/sauliiin)
