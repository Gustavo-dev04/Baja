"""ScanParts – demonstração ao vivo (notebook Windows com OpenVINO, ou Jetson).

    python demo.py --source 0 --backend openvino --device GPU
    python demo.py --source csi                          (Jetson, IMX219)
    python demo.py --source demo_imagens                 (sem câmera: gira entre as fotos da pasta)

Na tela: a câmera ao vivo com os furos que a IA acha (YOLO11n), a contagem e o FPS.
Teclas:  s = captura e gera o DESENHO TÉCNICO (abre numa janela e salva em capturas/)
         f = tela cheia liga/desliga      q (ou Esc) = sair
Se a webcam falhar, cai sozinho para --fallback (pasta de imagens) e avisa no terminal.
"""
from __future__ import annotations

import argparse
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ))

from scanparts import camera, infer  # noqa: E402

JANELA = "ScanParts – IA embarcada"
VERDE = (60, 255, 158)


def desenhar_overlay(img, caixas, confs, fps, n_furos, fonte_desc, msg=None):
    o = img
    h, w = o.shape[:2]
    e = max(0.6, w / 1280)
    for (x0, y0, x1, y1), c in zip(caixas, confs):
        cv2.rectangle(o, (int(x0), int(y0)), (int(x1), int(y1)), VERDE, max(2, int(2 * e)))
        cv2.putText(o, f"{c:.2f}", (int(x0), max(15, int(y0) - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.5 * e, VERDE, max(1, int(e)), cv2.LINE_AA)
    faixa = o.copy()
    cv2.rectangle(faixa, (0, 0), (w, int(52 * e)), (0, 0, 0), -1)
    cv2.addWeighted(faixa, 0.55, o, 0.45, 0, o)
    cv2.putText(o, "ScanParts", (int(14 * e), int(36 * e)), cv2.FONT_HERSHEY_SIMPLEX, 1.0 * e, VERDE, int(2 * e), cv2.LINE_AA)
    cv2.putText(o, f"Furos: {n_furos}   FPS: {fps:4.1f}   {fonte_desc}", (int(200 * e), int(34 * e)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7 * e, (255, 255, 255), max(1, int(2 * e)), cv2.LINE_AA)
    rodape = msg or "s = gerar desenho tecnico   f = tela cheia   q = sair"
    cv2.putText(o, rodape, (int(14 * e), h - int(16 * e)), cv2.FONT_HERSHEY_SIMPLEX, 0.6 * e, (255, 255, 255), max(1, int(2 * e)), cv2.LINE_AA)
    return o


def gerar_desenho(img, args):
    """Mesmo fluxo do comando 'desenhar': IA (furos + contorno) -> DXF, Fusion, folha PDF/PNG."""
    from scanparts import desenho
    from scanparts.exportar import exportar_dxf, exportar_fusion
    pasta = RAIZ / "capturas" / datetime.now().strftime("%Y%m%d_%H%M%S")
    pasta.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(pasta / "foto.jpg"), img)
    res = desenho.analisar(img, desenho.MODELO_FUROS, desenho.MODELO_SAM, args.conf, args.largura_mm)
    cv2.imwrite(str(pasta / "conferencia.jpg"), desenho.conferencia(img, res))
    exportar_dxf(pasta / "peca.dxf", res["contorno"], res["furos"], args.espessura)
    exportar_fusion(pasta / "peca_fusion.py", res["contorno"], res["furos"], args.espessura)
    desenho.folha_pdf(res, pasta / "desenho_tecnico.pdf", args.nome, args.espessura)
    return pasta, res


def _memoria_mb():
    try:
        import psutil
        return psutil.Process().memory_info().rss / 2**20
    except ImportError:
        return float("nan")


def teste_estabilidade(cap, modelo, args):
    """Loop da demo sem janela: inferência contínua + 1 desenho técnico por minuto; imprime FPS e memória."""
    t0 = t_rel = time.time()
    n = n_rel = 0
    mem0 = _memoria_mb()
    desenhos = 0
    try:
        while time.time() - t0 < args.teste_estabilidade:
            img = cap.ler()
            if img is None:
                continue
            modelo.predict(img, conf=args.conf, **infer.kwargs_predict(args.imgsz))
            n += 1; n_rel += 1
            if time.time() - t_rel >= 60:
                try:
                    gerar_desenho(img, args); desenhos += 1
                except Exception as e:
                    print(f"  desenho falhou nesta imagem: {e}")
                print(f"[{(time.time() - t0) / 60:4.1f} min] FPS {n_rel / (time.time() - t_rel):5.1f} | memória {_memoria_mb():7.1f} MB "
                      f"(início {mem0:.1f}) | desenhos gerados {desenhos}", flush=True)
                t_rel, n_rel = time.time(), 0
    finally:
        cap.parar()
    print(f"OK: {n} quadros em {(time.time() - t0) / 60:.1f} min, FPS médio {n / (time.time() - t0):.1f}, "
          f"memória {mem0:.0f} -> {_memoria_mb():.0f} MB, {desenhos} desenhos")


def main():
    ap = argparse.ArgumentParser(description="ScanParts – demo ao vivo")
    ap.add_argument("--source", default="0", help="0 (webcam), csi (Jetson), video.mp4 ou pasta de imagens")
    ap.add_argument("--fallback", default=str(RAIZ / "demo_imagens"), help="usado se a fonte principal falhar")
    ap.add_argument("--backend", default="openvino", choices=["openvino", "torch", "tensorrt"])
    ap.add_argument("--device", default="AUTO", choices=["GPU", "CPU", "AUTO"])
    ap.add_argument("--imgsz", type=int, default=640, help="entrada do modelo ao vivo (não muda a captura)")
    ap.add_argument("--conf", type=float, default=0.35)
    ap.add_argument("--nome", default="Peça")
    ap.add_argument("--espessura", type=float, default=3.0)
    ap.add_argument("--largura-mm", type=float, default=None)
    ap.add_argument("--janela", action="store_true", help="começa em janela em vez de tela cheia")
    ap.add_argument("--teste-estabilidade", type=float, default=0, metavar="SEG",
                    help="roda SEG segundos sem janela, registrando FPS e memória (teste dos 10 minutos)")
    args = ap.parse_args()

    infer.configurar(args.backend, args.device)
    print(f"Backend: {args.backend} | device: {args.device}")
    t0 = time.time()
    modelo = infer.yolo(RAIZ / "ia" / "modelos" / "furos_v1.pt", args.imgsz)
    infer.aquecer(modelo, args.imgsz, 5)
    # modelos do desenho técnico (furos em 1280 + contorno FastSAM): carrega já, para a tecla 's' não demorar
    from scanparts import desenho
    infer.aquecer(infer.yolo(desenho.MODELO_FUROS, 1280), 1280, 2)
    infer.aquecer(infer.fastsam(desenho.MODELO_SAM, 1024), 1024, 1)
    print(f"Modelos prontos em {time.time() - t0:.1f} s (com o cache, as próximas aberturas são mais rápidas)")

    try:
        fonte, desc = camera.abrir(args.source)
    except Exception as e:
        print(f"AVISO: {e}. Usando o fallback: {args.fallback}")
        fonte, desc = camera.abrir(args.fallback)
    cap = camera.CapturaThread(fonte)
    print(f"Fonte: {desc}")

    if args.teste_estabilidade:
        return teste_estabilidade(cap, modelo, args)

    cv2.namedWindow(JANELA, cv2.WINDOW_NORMAL)
    cheia = not args.janela
    if cheia:
        cv2.setWindowProperty(JANELA, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)

    fps, t_ant, msg, msg_ate = 0.0, time.time(), None, 0
    try:
        while True:
            img = cap.ler()
            if img is None:
                if cap.falhas > 50 and not desc.startswith("imagens"):
                    print("AVISO: a câmera parou de entregar quadros. Trocando para o fallback.")
                    cap.parar()
                    fonte, desc = camera.abrir(args.fallback)
                    cap = camera.CapturaThread(fonte)
                continue
            try:
                r = modelo.predict(img, conf=args.conf, **infer.kwargs_predict(args.imgsz))[0]
                caixas, confs = r.boxes.xyxy.tolist(), r.boxes.conf.tolist()
            except Exception as e:      # quadro ruim: pula e continua
                print(f"AVISO: quadro ignorado ({e})")
                continue
            agora = time.time()
            fps = 0.9 * fps + 0.1 * (1.0 / max(agora - t_ant, 1e-6)) if fps else 1.0 / max(agora - t_ant, 1e-6)
            t_ant = agora
            tela = desenhar_overlay(img.copy(), caixas, confs, fps, len(caixas), desc, msg if agora < msg_ate else None)
            cv2.imshow(JANELA, tela)
            k = cv2.waitKey(1) & 0xFF
            if k in (ord("q"), 27):
                break
            if k == ord("f"):
                cheia = not cheia
                cv2.setWindowProperty(JANELA, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN if cheia else cv2.WINDOW_NORMAL)
            if k == ord("s"):
                cv2.imshow(JANELA, desenhar_overlay(img.copy(), caixas, confs, fps, len(caixas), desc, "Gerando desenho tecnico..."))
                cv2.waitKey(1)
                try:
                    pasta, res = gerar_desenho(img, args)
                    folha = cv2.imread(str(pasta / "desenho_tecnico.png"))
                    cv2.namedWindow("Desenho técnico", cv2.WINDOW_NORMAL)
                    cv2.imshow("Desenho técnico", folha)
                    msg = f"Desenho salvo em capturas/{pasta.name}  ({len(res['furos'])} furos)"
                    print(msg)
                except Exception:
                    traceback.print_exc()
                    msg = "Nao deu para gerar o desenho desta imagem (veja o terminal). Tente outra posicao/luz."
                msg_ate = time.time() + 6
    finally:
        cap.parar()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
