#!/usr/bin/env bash
# Monta build/lambda/: código da API, dependências para Lambda arm64 (Python 3.12), o índice público,
# os tópicos do Entendimento das Juntas (/api/perguntar e /api/agente) e a legislação dividida em
# artigos (/api/agente). Monta também build/lambda_relator/: as rotas /api/relator/*, com o
# pdfplumber e o pacote autos_pbh e sem o índice (os dois juntos passariam do limite de 250 MB).
set -euo pipefail
cd "$(dirname "$0")/../.."
rm -rf build/lambda && mkdir -p build/lambda
python -m pip install --quiet --target build/lambda \
  --platform manylinux2014_aarch64 --implementation cp --python-version 3.12 --only-binary=:all: \
  -r infra/aws/requirements-lambda.txt
cp -r api build/lambda/
[ -f indice_publico.db ] || python -m api.indice
cp indice_publico.db build/lambda/
# Tópicos do Entendimento: gerados por python -m api.entendimento e versionados em site_data/.
cp site_data/entendimento.json build/lambda/
# Legislação: o mesmo JSONL do site (artigos, trechos riscados), gerado pelo jurisprudencia-extrator.
cp site_data/legislacao.jsonl build/lambda/
find build/lambda -name "__pycache__" -type d -prune -exec rm -rf {} +
du -sh build/lambda

rm -rf build/lambda_relator && mkdir -p build/lambda_relator
# O Pillow (do pdfplumber) só tem wheel manylinux_2_28 para arm64; o runtime python3.12 do Lambda
# (Amazon Linux 2023, glibc 2.34) aceita.
python -m pip install --quiet --target build/lambda_relator \
  --platform manylinux_2_28_aarch64 --platform manylinux2014_aarch64 --implementation cp --python-version 3.12 --only-binary=:all: \
  -r infra/aws/requirements-lambda-relator.txt
# autos_pbh é puro Python e vem do Git (a etiqueta fica em requirements-relator.txt); as dependências
# dele já estão acima, nas versões para arm64.
python -m pip install --quiet --target build/lambda_relator --no-deps "$(grep '^autos-pbh @' requirements-relator.txt)"
cp -r api build/lambda_relator/
find build/lambda_relator -name "__pycache__" -type d -prune -exec rm -rf {} +
du -sh build/lambda_relator
