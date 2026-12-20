"""Coleta fotos da peça para treinar o modelo de FORMA (segmentação).

Mostra a câmera e salva quadros LIMPOS (sem desenho na tela) em dados_forma/:
  - automático: 1 foto a cada --intervalo s, só quando a imagem mudou (mexeu a peça/câmera);
  - ESPAÇO: salva uma foto na hora;   a: liga/desliga o automático;   q/Esc: sai.

Uso:  python coletar.py --source http://192.168.15.3:4747/video
      Jetson: bash jetson/coletar.sh NOME_DA_PECA   (uma pasta por peça)
Dica: vá girando e mudando a peça de lugar na folha, inclinando um pouco o celular, com e sem luz extra.
      ~150 fotos em 2-3 minutos é o bastante. Sempre com a peça INTEIRA no quadro.
"""
import argparse
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from scanparts import camera

PASTA = Path(__file__).resolve().parent / "dados_forma"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", default="0", help="webcam (0, 1...), URL do DroidCam ou vídeo")
    ap.add_argument("--intervalo", type=float, default=0.8, help="segundos entre fotos automáticas")
    ap.add_argument("--max", type=int, default=300, help="para de salvar ao chegar nesse total")
    ap.add_argument("--peca", default=None, help="nome da peça (salva em dados_forma/<peca>/; uma pasta por peça)")
    args = ap.parse_args()

    global PASTA
    if args.peca:
        PASTA = PASTA / args.peca
    PASTA.mkdir(parents=True, exist_ok=True)
    fonte, desc = camera.abrir(args.source)
    cap = camera.CapturaThread(fonte)
    print(f"Fonte: {desc}\nSalvando em: {PASTA}")
    auto, t_ult, ult_peq = True, 0.0, None
    n = len(list(PASTA.glob("*.jpg")))
    cv2.namedWindow("Coleta - ScanParts", cv2.WINDOW_NORMAL)
    try:
        while True:
            img = cap.ler()
            if img is None:
                continue
            agora = time.time()
            peq = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (160, 90)).astype(np.float32)
            mudou = ult_peq is None or np.abs(peq - ult_peq).mean() > 2.5
            k = cv2.waitKey(1) & 0xFF
            salvar = k == ord(" ") or (auto and mudou and agora - t_ult >= args.intervalo)
            if salvar and n < args.max:
                nome = PASTA / f"{datetime.now():%Y%m%d_%H%M%S_%f}.jpg"
                cv2.imwrite(str(nome), img, [cv2.IMWRITE_JPEG_QUALITY, 92])
                n += 1
                t_ult, ult_peq = agora, peq
            tela = img.copy()
            h, w = tela.shape[:2]
            e = max(0.6, w / 1280)
            cor = (60, 220, 60) if auto else (0, 200, 255)
            txt = f"Fotos: {n}/{args.max}   auto: {'LIGADO' if auto else 'desligado'} (a)   ESPACO = foto   q = sair"
            cv2.rectangle(tela, (0, 0), (w, int(44 * e)), (0, 0, 0), -1)
            cv2.putText(tela, txt, (int(12 * e), int(30 * e)), cv2.FONT_HERSHEY_SIMPLEX, 0.8 * e, cor, max(1, int(2 * e)), cv2.LINE_AA)
            if salvar:
                cv2.rectangle(tela, (0, 0), (w - 1, h - 1), (255, 255, 255), int(8 * e))   # "flash"
            cv2.imshow("Coleta - ScanParts", tela)
            if k in (ord("q"), 27):
                break
            if k == ord("a"):
                auto = not auto
    finally:
        cap.parar()
        cv2.destroyAllWindows()
    print(f"{n} fotos em {PASTA}")


if __name__ == "__main__":
    main()
