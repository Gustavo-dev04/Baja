#!/usr/bin/env bash
# Antes da demo: modo de energia máximo e clocks travados no máximo (some ao reiniciar). Pede a senha.
sudo nvpmodel -m 0 2>/dev/null || true      # MAXN / 15 W (Orin Nano)
sudo jetson_clocks
sudo systemctl restart nvargus-daemon       # destrava a câmera se outro programa a deixou presa
echo "Turbo ligado:"; sudo nvpmodel -q 2>/dev/null | head -2
