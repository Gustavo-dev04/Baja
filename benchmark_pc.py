"""Mede o FPS do detector de furos (YOLO11n, 640) em cada backend/dispositivo e grava a tabela no README_PC.md.

    python benchmark_pc.py                  (OpenVINO CPU, GPU e AUTO + PyTorch CPU como referência)
    python benchmark_pc.py --n 100

O tempo do desenho técnico (FastSAM + YOLO 1280 + folha) também é medido uma vez por backend.
"""
from __future__ import annotations

import argparse
import platform
import re
import sys
import time
from pathlib import Path

import cv2

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ))

from scanparts import infer  # noqa: E402

PT = RAIZ / "ia" / "modelos" / "furos_v1.pt"


def medir(backend, device, img, n):
    infer._cache_modelos.clear()
    infer.configurar(backend, device)
    t = time.time()
    m = infer.yolo(PT, 640)
    infer.aquecer(m, 640, 5)
    abrir = time.time() - t
    t = time.time()
    for _ in range(n):
        m.predict(img, conf=0.35, **infer.kwargs_predict(640))
    fps = n / (time.time() - t)
    from scanparts import desenho
    t = time.time()
    try:
        desenho.analisar(img, desenho.MODELO_FUROS, desenho.MODELO_SAM, 0.35)
        t_des = time.time() - t
    except Exception:
        t_des = float("nan")
    return abrir, fps, t_des


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--imagem", default=str(RAIZ / "demo_imagens" / "01_flange_fundo_escuro.jpg"))
    a = ap.parse_args()
    img = cv2.imread(a.imagem)

    import openvino as ov
    disp = ov.Core().available_devices
    print("Dispositivos OpenVINO:", disp)
    casos = [("torch", "CPU")] + [("openvino", d) for d in ("CPU", "GPU", "AUTO") if d != "GPU" or any(x.startswith("GPU") for x in disp)]
    linhas = []
    for backend, device in casos:
        print(f"medindo {backend} {device} ...", flush=True)
        abrir, fps, t_des = medir(backend, device, img, a.n)
        linhas.append(f"| {backend} | {device} | FP32 (torch) |" if backend == "torch" else f"| {backend} | {device} | FP16 |")
        linhas[-1] += f" {fps:.1f} | {abrir:.1f} s | {t_des:.1f} s |"
        print(linhas[-1])

    tabela = ("| Backend | Dispositivo | Precisão | FPS ao vivo (YOLO 640) | Abrir + aquecer | Gerar desenho técnico |\n"
              "|---|---|---|---|---|---|\n" + "\n".join(linhas))
    cab = f"Medido em: {platform.processor() or platform.machine()} – {platform.system()} {platform.release()} – {time.strftime('%d/%m/%Y %H:%M')}"
    readme = RAIZ / "README_PC.md"
    txt = readme.read_text(encoding="utf-8")
    bloco = f"<!-- FPS_INICIO -->\n{cab}\n\n{tabela}\n<!-- FPS_FIM -->"
    txt = re.sub(r"<!-- FPS_INICIO -->.*?<!-- FPS_FIM -->", lambda _: bloco, txt, flags=re.S)
    readme.write_text(txt, encoding="utf-8")
    print("\nTabela gravada no README_PC.md")


if __name__ == "__main__":
    main()
