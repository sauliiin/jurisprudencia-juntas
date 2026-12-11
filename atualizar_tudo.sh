#!/usr/bin/env bash
# Atualiza o acervo público e publica no site. O extrator (jurisprudencia-extrator) traz as
# decisões novas do Drive, consulta os autos, mascara o autuado e grava aqui os JSONL e o marco;
# depois este script baixa o Entendimento das Juntas do Drive, retreina a IA do site, regera o
# índice público da API e envia (git add/commit/push) as mudanças em site_data/ e
# marco_atualizacao.json.
#
# Uso: ./atualizar_tudo.sh   (extrator em ../jurisprudencia-extrator ou em EXTRATOR_DIR)
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

EXTRATOR_DIR="${EXTRATOR_DIR:-../jurisprudencia-extrator}"
if [ ! -x "$EXTRATOR_DIR/atualizar.sh" ]; then
  echo "Extrator não encontrado em $EXTRATOR_DIR: clone github.com/sauliiin/jurisprudencia-extrator" \
    "ao lado deste repositório ou defina EXTRATOR_DIR." >&2
  exit 1
fi

echo "== 1/4 Extrator: votos, links públicos, pareceres e legislação ($EXTRATOR_DIR/atualizar.sh) =="
# Credenciais do Drive e login da fonte de autos ficam na pasta do extrator.
SITE_DIR="$(pwd)" "$EXTRATOR_DIR/atualizar.sh"

echo "== 2/4 Baixando o Entendimento das Juntas do Drive (python3 -m api.entendimento) =="
# Tópicos usados por /api/perguntar. Se o Drive falhar, o site segue com a versão anterior.
set +e
python3 -u -m api.entendimento
status=$?
set -e
if [ "$status" -ne 0 ]; then
  echo "[aviso] Entendimento não baixado; mantendo site_data/entendimento.json anterior."
fi

echo
echo "== 3/4 Retreinando a IA do site (treinar_ia.py) =="
# O modelo é refeito com o acervo atualizado. Se falhar (ex.: numpy ausente), o site continua
# funcionando com o modelo anterior; só os votos novos ficam fora dos "casos semelhantes".
set +e
python3 -u treinar_ia.py
status=$?
set -e
if [ "$status" -ne 0 ]; then
  echo "[aviso] treinar_ia.py falhou; mantendo o modelo anterior em site_data/ia/."
  git checkout -- site_data/ia 2>/dev/null || true
fi

echo
echo "== 4/4 Regerando o índice público da API (python3 -m api.indice) =="
# Montado do votos.jsonl mascarado, com o resultado lido pela IA retreinada acima. Fica fora
# do Git (é grande); a API em produção recebe o arquivo por volume.
python3 -u -m api.indice

echo
echo "== Publicando no Git =="
git add site_data/votos.jsonl site_data/pareceres.jsonl site_data/legislacao.jsonl site_data/entendimento.json \
  marco_atualizacao.json site_data/ia

if git diff --cached --quiet; then
  echo "Nada novo para publicar (nenhuma mudança em site_data/ ou marco_atualizacao.json)."
  exit 0
fi

git commit -m "Atualiza acervo público: votos, pareceres, legislação e Entendimento ($(date '+%Y-%m-%d %H:%M'))"
git push

echo
echo "Concluído: site atualizado e publicado."
