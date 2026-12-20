#!/usr/bin/env bash
# Sobe as fotos de dados_forma/ para o GitHub (branch dados-pecas) sem mexer no código. Uso: bash jetson/enviar_fotos.sh
# Senha do GitHub NÃO funciona: use um token (github.com > Settings > Developer settings > Personal access tokens).
cd "$(dirname "$0")/.."
N=$(find dados_forma -name '*.jpg' 2>/dev/null | wc -l)
[ "$N" -gt 0 ] || { echo "Nenhuma foto em dados_forma/. Rode antes: bash jetson/coletar.sh NOME_DA_PECA"; exit 1; }
git config --global credential.helper store      # digita o token uma vez só
ATUAL=$(git branch --show-current)
[ "$ATUAL" = "dados-pecas" ] && ATUAL=pc-demo
voltar() { git checkout -q "$ATUAL"; git stash pop -q 2>/dev/null || true; }
trap voltar EXIT                                  # volta para o código mesmo se o envio falhar
git stash -u -q 2>/dev/null || true
git checkout -q -B dados-pecas
git add -f dados_forma
git commit -q -m "fotos de peças novas ($(date +%d/%m\ %H:%M))" || echo "(fotos já estavam no commit)"
echo "Enviando $N fotos... (usuário: Gustavo-dev04 | senha: o TOKEN do GitHub)"
git push -q -f -u origin dados-pecas && echo "OK: $N fotos enviadas (branch dados-pecas)"
