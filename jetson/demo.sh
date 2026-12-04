#!/usr/bin/env bash
# Demo ao vivo com a IMX219 (CSI) e TensorRT. Uso: bash jetson/demo.sh   (outras opções vão direto pro demo.py)
cd "$(dirname "$0")/.."
# modelo novo (git pull)? converte ANTES, em processo separado: converter com a demo aberta estoura a memória e trava
bash jetson/preparar_modelos.sh || { echo "Conversão falhou: rode 'bash jetson/preparar_modelos.sh' e veja o erro."; exit 1; }
source .venv/bin/activate
export DISPLAY=${DISPLAY:-:0}
export YOLO_AUTOINSTALL=false
python demo.py --source csi --backend tensorrt "$@"
