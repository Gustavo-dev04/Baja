#!/usr/bin/env bash
# Sobe as fotos de dados_forma/ para o GitHub (branch dados-pecas) sem mexer no código. Uso: bash jetson/enviar_fotos.sh
set -e
cd "$(dirname "$0")/.."
ATUAL=$(git branch --show-current)
git stash -u -q 2>/dev/null || true
git checkout -q -B dados-pecas
git add -f dados_forma
git commit -q -m "fotos de peças novas ($(date +%d/%m\ %H:%M))" || echo "(nada novo para enviar)"
git push -q -f -u origin dados-pecas
git checkout -q "$ATUAL"
git stash pop -q 2>/dev/null || true
echo "Fotos enviadas (branch dados-pecas): $(find dados_forma -name '*.jpg' | wc -l) fotos"
