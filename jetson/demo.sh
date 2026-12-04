#!/usr/bin/env bash
# Demo ao vivo com a IMX219 (CSI) e TensorRT. Uso: bash jetson/demo.sh   (outras opções vão direto pro demo.py)
cd "$(dirname "$0")/.."
source .venv/bin/activate
export DISPLAY=${DISPLAY:-:0}
export YOLO_AUTOINSTALL=false
python demo.py --source csi --backend tensorrt "$@"
