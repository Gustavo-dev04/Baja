#!/usr/bin/env bash
# Diagnóstico da IMX219: lista os modos do sensor e testa a abertura pelo Python (o mesmo caminho da demo).
cd "$(dirname "$0")/.."
source .venv/bin/activate
sudo systemctl restart nvargus-daemon; sleep 2
echo "== modos que o driver anuncia:"
gst-launch-1.0 -v nvarguscamerasrc num-buffers=1 ! fakesink 2>&1 | grep -iE "mode|width|GST_ARGUS" | head -20
echo "== abrindo pelo Python:"
python -c "
from scanparts import camera
f, d = camera.abrir('csi'); ok, img = f.read(); print(d, 'quadro ok:', ok, None if img is None else img.shape); f.release()"
