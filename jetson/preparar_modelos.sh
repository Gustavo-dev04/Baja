#!/usr/bin/env bash
# Converte os modelos para TensorRT SOZINHO (sem câmera nem demo abertos), com swap para não travar o Jetson.
# Roda sozinho pelo demo.sh quando um modelo mudou (git pull); pode rodar na mão: bash jetson/preparar_modelos.sh
cd "$(dirname "$0")/.."
source .venv/bin/activate
export YOLO_AUTOINSTALL=false
PRECISA=$(python - <<'PY'
from pathlib import Path
m = Path("ia/modelos")
alvos = [("furos_v1.pt", 640), ("furos_v1.pt", 1280), ("forma_v1.pt", 640), ("FastSAM-s.pt", 1024)]
falta = [p for p, s in alvos if (m / p).exists() and not ((m / f"{Path(p).stem}_{s}.engine").exists()
         and (m / f"{Path(p).stem}_{s}.engine").stat().st_mtime >= (m / p).stat().st_mtime)]
print(" ".join(falta))
PY
)
[ -z "$PRECISA" ] && exit 0
echo "== Modelos novos para converter: $PRECISA (só desta vez, alguns minutos; NÃO mexa no Jetson enquanto isso)"
SWAP_MB=$(awk '/SwapTotal/ {print int($2/1024)}' /proc/meminfo)
if [ "$SWAP_MB" -lt 3000 ]; then
  echo "Swap só com ${SWAP_MB} MB: criando /swapfile de 4 GB (pede a senha; só na 1ª vez)"
  if [ ! -f /swapfile ]; then sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile; fi
  sudo swapon /swapfile 2>/dev/null || true
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi
sudo systemctl stop nvargus-daemon 2>/dev/null || true      # libera a memória da câmera durante a conversão
python -c "from scanparts import infer; infer.preparar_tensorrt()"
R=$?
sudo systemctl start nvargus-daemon 2>/dev/null || true
sleep 2
exit $R
