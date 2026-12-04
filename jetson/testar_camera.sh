#!/usr/bin/env bash
# Diagnóstico da IMX219: abre pelo Python (mesmo caminho da demo) logo após reiniciar o serviço da câmera.
cd "$(dirname "$0")/.."
source .venv/bin/activate
sudo systemctl restart nvargus-daemon; sleep 3
echo "== abrindo pelo Python:"
python -c "
from scanparts import camera
f, d = camera.abrir('csi'); ok, img = f.read(); print(d, 'quadro ok:', ok, None if img is None else img.shape); f.release()"
