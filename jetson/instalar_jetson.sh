#!/usr/bin/env bash
# ScanParts no Jetson Orin Nano RECÉM-FORMATADO. Rodar de dentro da pasta do projeto:
#     bash jetson/instalar_jetson.sh
# Cria o venv .venv (enxergando o OpenCV e o TensorRT do JetPack), instala PyTorch para Jetson, Ultralytics e o resto,
# testa a câmera CSI e converte os modelos para TensorRT. Pode rodar de novo sem problema (pula o que já está pronto).
set -e
cd "$(dirname "$0")/.."
RAIZ=$(pwd)
B=https://github.com/ultralytics/assets/releases/download/v0.0.0
ok()   { echo -e "\e[32m[ok]\e[0m $*"; }
aviso(){ echo -e "\e[33m[!]\e[0m $*"; }
erro() { echo -e "\e[31m[ERRO]\e[0m $*"; exit 1; }

echo "== 1. Sistema"
[ -f /etc/nv_tegra_release ] || erro "Isto não parece um Jetson (sem /etc/nv_tegra_release)."
L4T=$(head -1 /etc/nv_tegra_release | sed -E 's/# R([0-9]+).*/\1/')
PY=$(python3 -c 'import sys; print(f"{sys.version_info[0]}{sys.version_info[1]}")')
echo "L4T R$L4T, Python $PY"
case "$L4T" in
  38|39) JP=7; [ "$PY" = "312" ] || erro "JetPack 7 deveria ter Python 3.12";;
  36) JP=6; [ "$PY" = "310" ] || erro "JetPack 6 deveria ter Python 3.10";;
  35) JP=5; [ "$PY" = "38" ]  || erro "JetPack 5 deveria ter Python 3.8";;
  *)  erro "JetPack não suportado (L4T R$L4T). Use JetPack 5, 6 ou 7.";;
esac
ok "JetPack $JP"

echo "== 2. Pacotes do sistema (pede a senha)"
sudo apt-get update -y
sudo apt-get install -y python3-pip python3-venv python3-dev libopenblas-dev git curl
# CUDA/TensorRT/OpenCV do JetPack: a imagem de SD normalmente já tem; se faltar, instala (demora e baixa ~2 GB)
if ! python3 -c "import tensorrt" 2>/dev/null || ! python3 -c "import cv2" 2>/dev/null; then
  aviso "TensorRT ou OpenCV do JetPack faltando: instalando nvidia-jetpack (demora)"
  sudo apt-get install -y nvidia-jetpack
fi
[ "$JP" = 6 ] && sudo apt-get install -y libcusparselt0 libcusparselt-dev 2>/dev/null || true
python3 -c "import tensorrt as t; print('TensorRT', t.__version__)" || erro "TensorRT do sistema não importa."
python3 - <<'EOF' || aviso "O OpenCV do sistema está SEM GStreamer: a câmera CSI não vai abrir."
import cv2, re
g = re.search(r"GStreamer:\s*(\w+)", cv2.getBuildInformation())
print("OpenCV", cv2.__version__, "GStreamer:", g.group(1) if g else "?")
assert g and g.group(1) == "YES"
EOF

echo "== 3. Modo de energia máximo (FPS) — volta ao normal se reiniciar, rode jetson/turbo.sh antes da demo"
sudo nvpmodel -m 0 || true
sudo jetson_clocks || true

echo "== 4. venv .venv (com os pacotes do sistema: OpenCV com GStreamer e TensorRT)"
[ -d .venv ] || python3 -m venv --system-site-packages .venv
source .venv/bin/activate
pip install -U pip wheel
if [ "$JP" = 7 ]; then
  # JetPack 7 (CUDA 13): o torch do PyPI não serve; instala o ultralytics e depois troca o torch pelo build CUDA 13
  pip install ultralytics
  if ! python -c "import torch; assert torch.cuda.is_available()" 2>/dev/null; then
    pip install --force-reinstall --no-deps torch torchvision --index-url https://download.pytorch.org/whl/cu130
    pip install torch torchvision --index-url https://download.pytorch.org/whl/cu130   # dependências que faltarem
  fi
elif ! python -c "import torch; assert torch.cuda.is_available()" 2>/dev/null; then
  if [ "$JP" = 6 ]; then
    pip install "$B/torch-2.5.0a0+872d972e41.nv24.08-cp310-cp310-linux_aarch64.whl" \
                "$B/torchvision-0.20.0a0+afc54f7-cp310-cp310-linux_aarch64.whl"
  else
    pip install "$B/torch-2.2.0-cp38-cp38-linux_aarch64.whl" "$B/torchvision-0.17.2+c1d70fe-cp38-cp38-linux_aarch64.whl"
  fi
fi
pip install ultralytics ezdxf pillow pyserial matplotlib trimesh shapely mapbox-earcut onnx onnxslim
# o Ultralytics puxa o opencv-python do pip, que NÃO tem GStreamer e esconde o do JetPack: tira
pip uninstall -y opencv-python opencv-python-headless opencv-contrib-python 2>/dev/null || true
# o OpenCV do JetPack (e o torch do JP5/6) foram compilados com numpy 1.x: tudo tem que aceitar numpy 1.26
pip install "numpy<2" "ml_dtypes>=0.5.4,<0.6"
pip uninstall -y onnxruntime onnxruntime-gpu 2>/dev/null || true    # não é usado e o novo exige numpy 2
export YOLO_AUTOINSTALL=false
python - <<'EOF'
import torch, cv2, re, onnx, numpy
print("numpy", numpy.__version__, "| onnx", onnx.__version__)
print("torch", torch.__version__, "CUDA:", torch.cuda.is_available())
assert torch.cuda.is_available(), "torch sem CUDA"
print("cv2", cv2.__version__, "de", cv2.__file__)
assert "YES" in re.search(r"GStreamer:\s*(\w+)", cv2.getBuildInformation()).group(1), "cv2 sem GStreamer"
EOF
ok "Python pronto"

echo "== 5. Câmera CSI"
if gst-launch-1.0 -q nvarguscamerasrc num-buffers=10 ! fakesink 2>/dev/null; then
  ok "IMX219 respondeu"
else
  aviso "Câmera não abriu. Confira o cabo (contatos azuis para o lado certo), rode 'sudo systemctl restart nvargus-daemon' e tente de novo."
fi

echo "== 6. Modelos -> TensorRT FP16 (1ª vez: alguns minutos por modelo)"
python -c "from scanparts import infer; infer.preparar_tensorrt()" || aviso "Conversão falhou; a demo ainda roda com --backend torch."
ok "Pronto. Rode:  bash jetson/demo.sh"
