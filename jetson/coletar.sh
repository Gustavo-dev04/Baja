#!/usr/bin/env bash
# Fotos de UMA peça nova para treinar a IA. Uso: bash jetson/coletar.sh NOME_DA_PECA   (ex.: flange_a)
# Salva em dados_forma/NOME_DA_PECA/. Gire e mude a peça de lugar; sem mão no quadro; peça INTEIRA na imagem.
cd "$(dirname "$0")/.."
[ -n "$1" ] || { echo "Uso: bash jetson/coletar.sh NOME_DA_PECA"; exit 1; }
source .venv/bin/activate
export DISPLAY=${DISPLAY:-:0}
python coletar.py --source csi --peca "$1" --max 80 --intervalo 1.0
