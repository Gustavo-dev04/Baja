"""ScanParts – demonstração ao vivo (notebook Windows com OpenVINO, ou Jetson).

    python demo.py --source 0 --backend openvino --device GPU
    python demo.py --source http://192.168.15.3:4747/video          (DroidCam pelo Wi-Fi)
    python demo.py --source csi                                     (Jetson, IMX219)
    python demo.py --source demo_imagens                            (sem câmera: fotos de exemplo)

Na tela, ao vivo:
  * FUROS: a nossa IA (YOLO11n) + rastreamento entre quadros (o furo só aparece depois de confirmado
    em alguns quadros e só some depois de sumir por vários: a contagem fica estável);
  * FORMA: o contorno da peça, recalculado em segundo plano (~3x/s) e estabilizado: média no tempo + simetria da peça.
Teclas:  s = gera a PEÇA: desenho técnico (PDF), DXF, peça 3D (STL) e script do Fusion; abre o desenho e, se o add-in estiver instalado (python instalar_fusion.py), o Fusion cria a peça sozinho
         f = tela cheia      q (ou Esc) = sair
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import threading
import time
import traceback
from collections import deque
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ))

from scanparts import camera, infer  # noqa: E402

JANELA = "ScanParts – IA embarcada"
VERDE = (60, 255, 158)
AMARELO = (0, 210, 255)
CAPTURAS = RAIZ / "capturas"
TRAVA_SAM = threading.Lock()          # o FastSAM é usado pela thread da forma e pela tecla 's'


# ------------------------------------------------------------------------------------- furos estáveis
def _iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    i = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0.0


class RastreadorFuros:
    """Liga as caixas de um quadro às do anterior (IoU). Confirma com N acertos, apaga depois de M faltas."""

    def __init__(self, confirmar=3, esquecer=10, conf_novo=0.35):
        self.trilhas = []          # dicts: caixa (suavizada), conf, acertos, faltas
        self.confirmar, self.esquecer, self.conf_novo = confirmar, esquecer, conf_novo

    def atualizar(self, caixas, confs):
        livres = list(range(len(caixas)))
        pares = sorted(((_iou(t["caixa"], caixas[j]), i, j) for i, t in enumerate(self.trilhas) for j in livres), reverse=True)
        usadas_t, usadas_d = set(), set()
        for iou, i, j in pares:
            if iou < 0.25 or i in usadas_t or j in usadas_d:
                continue
            t = self.trilhas[i]
            t["caixa"] = [0.8 * a + 0.2 * b for a, b in zip(t["caixa"], caixas[j])]   # tela estável (o desenho usa a foto)
            t["conf"] = 0.7 * t["conf"] + 0.3 * confs[j]
            t["acertos"] += 1
            t["faltas"] = 0
            usadas_t.add(i); usadas_d.add(j)
        for i, t in enumerate(self.trilhas):
            if i not in usadas_t:
                t["faltas"] += 1
        for j in livres:
            if j not in usadas_d and confs[j] >= self.conf_novo:
                self.trilhas.append({"caixa": list(caixas[j]), "conf": confs[j], "acertos": 1, "faltas": 0})
        self.trilhas = [t for t in self.trilhas if t["faltas"] <= self.esquecer]

    def confirmados(self):
        return [t for t in self.trilhas if t["acertos"] >= self.confirmar]


# ------------------------------------------------------------------------------------- forma ao vivo
def simetrizar(m, centros, iou_min=0.75):
    """Máscara (float 0..1, já reduzida) + centros dos furos na mesma escala -> média com os espelhos da peça.
    O espelho é achado pelos furos (homografia furo->furo espelhado), então vale com a câmera inclinada."""
    C = np.asarray(centros, np.float32).reshape(-1, 2)
    if len(C) < 6:
        return m
    o = C.mean(0)
    h, w = m.shape
    A = m > 0.5
    achados = []
    for t in np.radians(np.arange(0, 180, 7.5)):
        u = np.array([np.cos(t), np.sin(t)], np.float32)
        Cr = 2 * (((C - o) @ u)[:, None] * u) - (C - o) + o
        d = np.linalg.norm(Cr[:, None] - C[None], axis=2)
        j = d.argmin(1)
        tol = 0.6 * np.median(np.sort(np.linalg.norm(C[:, None] - C[None], axis=2), 1)[:, 1])  # ~ meio vão entre furos
        if np.median(d.min(1)) > 0.35 * tol or len(set(j.tolist())) < 0.8 * len(C):   # os furos têm que casar bem
            continue
        T, _ = cv2.findHomography(C, C[j], cv2.RANSAC, max(2.0, tol / 2))
        if T is None:
            continue
        r = cv2.warpPerspective(m, T, (w, h))
        B = r > 0.5
        iou = (A & B).sum() / max((A | B).sum(), 1)
        if iou >= iou_min:
            achados.append((iou, t, r))
    # no máximo 2 eixos diferentes (o melhor e outro a >= 30°)
    achados.sort(key=lambda a: -a[0])
    usados = []
    for iou, t, r in achados:
        if all(abs((np.degrees(t - t2) + 90) % 180 - 90) >= 30 for t2, _ in usados):
            usados.append((t, r))
        if len(usados) == 2:
            break
    if not usados:
        return m
    return (m + sum(r for _, r in usados)) / (1 + len(usados))


class FormaAoVivo(threading.Thread):
    """Recalcula o contorno da peça em segundo plano (não trava o vídeo).
    Fica estável: média no tempo (alinhada pelo centro dos furos) + média com os espelhos da peça (simetria)."""

    ESC = 0.5                          # a média é feita em meia resolução (rápido)

    def __init__(self, intervalo=0.35, peso_novo=0.3):
        super().__init__(daemon=True)
        self.intervalo, self.peso_novo = intervalo, peso_novo
        self.entrada = None            # (img, caixas)
        self.contorno = None           # Nx2 px
        self.aberturas = []            # contornos internos (janelas/rasgos), px
        self.cortada = False
        self.rodando = True
        self.t_ult = 0.0
        self.media, self.c_ult, self.n, self.falhas = None, None, 0, 0

    def enviar(self, img, caixas):
        if time.time() - self.t_ult >= self.intervalo:
            self.entrada = (img, caixas)

    def _acumular(self, img, contorno, centros, aberturas=()):
        e = self.ESC
        h, w = int(img.shape[0] * e), int(img.shape[1] * e)
        m = np.zeros((h, w), np.float32)
        cv2.drawContours(m, [(contorno * e).astype(np.int32).reshape(-1, 1, 2)], -1, 1.0, -1)
        for c in aberturas:
            cv2.drawContours(m, [(c * e).astype(np.int32).reshape(-1, 1, 2)], -1, 0.0, -1)
        cs = np.asarray(centros, float).reshape(-1, 2) * e
        m = simetrizar(m, cs)
        mo = cv2.moments((m > 0.5).astype(np.uint8), binaryImage=True)
        if mo["m00"] == 0:
            return None
        c = cs.mean(0) if len(cs) >= 4 else np.array([mo["m10"], mo["m01"]]) / mo["m00"]
        if self.media is None or self.media.shape != m.shape or np.linalg.norm(c - self.c_ult) > 0.1 * np.sqrt(mo["m00"]):
            self.media, self.n = m, 1                      # peça nova ou mexeu muito: recomeça
        else:
            dx, dy = c - self.c_ult                         # mexeu pouco: arrasta a média junto
            if abs(dx) + abs(dy) > 0.5:
                self.media = cv2.warpAffine(self.media, np.float32([[1, 0, dx], [0, 1, dy]]), (w, h))
            self.n += 1
            a = max(self.peso_novo, 1.0 / self.n)
            self.media = (1 - a) * self.media + a * m
        self.c_ult = c
        cs_, hier = cv2.findContours((self.media >= 0.5).astype(np.uint8), cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
        if not cs_:
            return None
        from scanparts import desenho
        ext = [i for i in range(len(cs_)) if hier[0][i][3] < 0]
        ie = max(ext, key=lambda i: cv2.contourArea(cs_[i]))
        amin = 0.002 * cv2.contourArea(cs_[ie])
        self.aberturas = [desenho._suavizar(cs_[i].reshape(-1, 2).astype(float), frac=0.006) / e
                          for i in range(len(cs_)) if hier[0][i][3] == ie and cv2.contourArea(cs_[i]) >= amin]
        return desenho._suavizar(cs_[ie].reshape(-1, 2).astype(float), frac=0.006) / e

    def run(self):
        from scanparts import desenho
        while self.rodando:
            if self.entrada is None:
                time.sleep(0.02)
                continue
            img, caixas = self.entrada
            self.entrada = None
            self.t_ult = time.time()
            try:
                cx = np.array(caixas, float).reshape(-1, 4)
                centros = np.c_[(cx[:, 0] + cx[:, 2]) / 2, (cx[:, 1] + cx[:, 3]) / 2] if len(cx) else np.zeros((0, 2))
                with TRAVA_SAM:
                    contorno, _ = desenho._mascara_peca(img, desenho.MODELO_SAM, centros, cx)
                self.cortada = desenho.toca_borda(contorno, img.shape)
                if self.cortada:
                    self.contorno, self.media = None, None
                else:
                    contorno = np.asarray(contorno, float).reshape(-1, 2)
                    try:
                        abert, _ = desenho._aberturas(img, desenho._cheia(contorno, img.shape), cx)
                    except Exception:
                        abert = []
                    self.contorno = self._acumular(img, contorno, centros, abert)
                self.falhas = 0
            except Exception:
                self.falhas += 1                 # uma falha não apaga o contorno; várias seguidas, sim
                if self.falhas >= 4:
                    self.contorno, self.media = None, None


# ------------------------------------------------------------------------------------- tela
def furos_homogeneos(trilhas, salto=1.15):
    """Centros + diâmetros dos furos, com o diâmetro igualado dentro de cada grupo (furos iguais = mesmo círculo)."""
    if not trilhas:
        return [], []
    cx = np.array([t["caixa"] for t in trilhas], float)
    cen = np.c_[(cx[:, 0] + cx[:, 2]) / 2, (cx[:, 1] + cx[:, 3]) / 2]
    d = 0.5 * ((cx[:, 2] - cx[:, 0]) + (cx[:, 3] - cx[:, 1]))
    ordem = np.argsort(d)
    saida, grupo = d.copy(), [ordem[0]]
    for a, b in zip(ordem[:-1], ordem[1:]):
        if d[b] > salto * d[a]:
            saida[grupo] = np.median(d[grupo]); grupo = []
        grupo.append(b)
    saida[grupo] = np.median(d[grupo])
    return cen, saida


def desenhar_overlay(img, trilhas, contorno, fps, fonte_desc, msg=None, cortada=False, aberturas=()):
    o = img
    h, w = o.shape[:2]
    e = max(0.6, w / 1280)
    if contorno is not None:
        cv2.polylines(o, [contorno.astype(np.int32).reshape(-1, 1, 2)], True, VERDE, max(2, int(3 * e)), cv2.LINE_AA)
        for c in aberturas:
            cv2.polylines(o, [c.astype(np.int32).reshape(-1, 1, 2)], True, VERDE, max(2, int(2 * e)), cv2.LINE_AA)
    for (x, y), d in zip(*furos_homogeneos(trilhas)):
        cv2.circle(o, (int(round(x)), int(round(y))), int(round(d / 2)), AMARELO, max(2, int(2 * e)), cv2.LINE_AA)
    faixa = o.copy()
    cv2.rectangle(faixa, (0, 0), (w, int(52 * e)), (0, 0, 0), -1)
    cv2.addWeighted(faixa, 0.55, o, 0.45, 0, o)
    forma = "Forma: OK" if contorno is not None else ("Forma: peca cortada - afaste a camera" if cortada else "Forma: procurando...")
    cv2.putText(o, "ScanParts", (int(14 * e), int(36 * e)), cv2.FONT_HERSHEY_SIMPLEX, 1.0 * e, VERDE, int(2 * e), cv2.LINE_AA)
    cv2.putText(o, f"Furos: {len(trilhas)}   {forma}   FPS: {fps:4.1f}", (int(200 * e), int(34 * e)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7 * e, (255, 255, 255), max(1, int(2 * e)), cv2.LINE_AA)
    rodape = msg or f"s = gerar peca (desenho + DXF + 3D + Fusion)   f = tela cheia   q = sair   |   {fonte_desc}"
    cv2.putText(o, rodape, (int(14 * e), h - int(16 * e)), cv2.FONT_HERSHEY_SIMPLEX, 0.55 * e, (255, 255, 255), max(1, int(2 * e)), cv2.LINE_AA)
    return o


# ------------------------------------------------------------------------------------- escala (calibração)
CALIBRACAO = RAIZ / "ia" / "escala_camera.json"     # mm por pixel desta câmera nesta altura (fica só no aparelho)


def ler_calibracao(shape):
    try:
        d = json.loads(CALIBRACAO.read_text())
        if tuple(d["resolucao"]) == tuple(shape[:2]):
            return float(d["mm_por_px"])
        print(f"AVISO: calibração feita em {d['resolucao']}, a câmera está em {shape[:2]}: ignorada. Calibre de novo.")
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"AVISO: calibração ilegível ({e})")
    return None


def salvar_calibracao(mm_por_px, shape):
    CALIBRACAO.write_text(json.dumps({"mm_por_px": mm_por_px, "resolucao": list(shape[:2]),
                                      "data": datetime.now().isoformat(timespec="seconds")}))


# ------------------------------------------------------------------------------------- gerar a peça
def gerar_peca(img, args, quadros=None):
    """IA (furos + contorno) -> desenho técnico PDF/PNG, DXF, STL, script do Fusion; avisa o add-in do Fusion.
    `quadros`: vários quadros seguidos (o último = img). Furos por maioria e forma por votação: resultado estável."""
    from scanparts import desenho
    from scanparts.exportar import exportar_dxf, exportar_fusion
    pasta = CAPTURAS / datetime.now().strftime("%Y%m%d_%H%M%S")
    pasta.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(pasta / "foto.jpg"), img)
    cal = ler_calibracao(img.shape)
    largura = args.calibrar_mm or args.largura_mm
    with TRAVA_SAM:
        res = desenho.analisar(quadros if quadros and len(quadros) > 1 else img, desenho.MODELO_FUROS, desenho.MODELO_SAM, args.conf, largura,
                              regularizar=not args.sem_regularizar, mm_por_px=cal)
    tam_px = res["_px"]["tamanho_px"]
    if args.calibrar_mm:          # peça de medida conhecida: guarda mm por pixel desta câmera nesta altura
        salvar_calibracao(args.calibrar_mm / tam_px, img.shape)
        res["conferencia_escala"] = f"CALIBRADO: {args.calibrar_mm:.1f} mm = {tam_px:.0f} px ({args.calibrar_mm / tam_px:.4f} mm/px)"
    elif args.largura_mm and cal:  # teste de medição: o que a câmera (calibrada) mediu x o paquímetro
        med = cal * tam_px
        res["conferencia_escala"] = (f"Camera mediu {med:.1f} mm x paquimetro {args.largura_mm:.1f} mm "
                                     f"(erro {med - args.largura_mm:+.1f} mm, {100 * (med / args.largura_mm - 1):+.1f}%)")
    if res.get("conferencia_escala"):
        print(res["conferencia_escala"])
        (pasta / "medicao.txt").write_text(res["conferencia_escala"] + "\n", encoding="utf-8")
    eng = res.get("engrenagem")
    if eng:
        print(f"Engrenagem: {eng['dentes']} dentes" + (f", Ø ext. {eng['diametro_externo']} mm, módulo ≈ "
              f"{eng['modulo_calc']}" if eng.get("diametro_externo") else " (sem escala: módulo não calculado)"))
    cv2.imwrite(str(pasta / "conferencia.jpg"), desenho.conferencia(img, res))
    abert = res.get("aberturas", [])
    exportar_dxf(pasta / "peca.dxf", res["contorno"], res["furos"], args.espessura, abert)
    # Fusion: as aberturas entram no mesmo esboço; o perfil maior (chapa) já sai descontando elas
    exportar_fusion(pasta / "peca_fusion.py", list(res["contorno"]) + [e for a in abert for e in a["contorno"]],
                    res["furos"], args.espessura)
    desenho.folha_pdf(res, pasta / "desenho_tecnico.pdf", args.nome, args.espessura)
    try:   # JSON fatec-chapa v1.0 -> C.A.FATEC.R.B (python -m plasma peca_fatec.json -> G-code da plasma)
        from scanparts.fatec_chapa import exportar_fatec_chapa
        exportar_fatec_chapa(pasta / "peca_fatec.json", res, espessura=args.espessura, nome=args.nome,
                             job="SCAN-" + pasta.name)
    except Exception as e:
        print(f"AVISO: JSON fatec-chapa não gerado: {e}")
    try:
        desenho.exportar_stl(res, pasta / "peca_3d.stl", args.espessura)
    except Exception as e:
        print(f"AVISO: peça 3D (STL) não gerada: {e}")
    # o add-in do Fusion vigia este arquivo e cria a peça num design novo
    (CAPTURAS / "ultimo.json").write_text(json.dumps({"script": str(pasta / "peca_fusion.py"), "pasta": str(pasta),
                                                      "nome": args.nome, "furos": len(res["furos"])}, ensure_ascii=False),
                                          encoding="utf-8")
    return pasta, res


def abrir_fusion():
    """Windows: se o Fusion não estiver aberto, abre (o add-in ScanParts pega a peça assim que ele carregar)."""
    if platform.system() != "Windows":
        return
    try:
        import subprocess
        lista = subprocess.run(["tasklist"], capture_output=True, text=True).stdout.lower()
        if "fusion360.exe" in lista or "fusion.exe" in lista:
            return
        import glob
        base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Autodesk", "webdeploy", "production")
        cands = sorted(glob.glob(os.path.join(base, "*", "FusionLauncher.exe")) + glob.glob(os.path.join(base, "*", "Fusion360.exe")),
                       key=os.path.getmtime, reverse=True)
        if cands:
            subprocess.Popen([cands[0]])
            print("Abrindo o Fusion... a peça aparece sozinha quando ele terminar de carregar (add-in ScanParts).")
        else:
            print("AVISO: não achei o Fusion instalado. Abra o Fusion manualmente.")
    except Exception as e:
        print(f"AVISO: não consegui abrir o Fusion: {e}")


def abrir_arquivo(caminho: Path):
    """Abre com o programa padrão do sistema (PDF -> leitor, STL -> Visualizador 3D no Windows)."""
    try:
        if platform.system() == "Windows":
            os.startfile(str(caminho))                     # noqa: S606
        elif platform.system() == "Darwin":
            os.system(f'open "{caminho}"')
        else:
            os.system(f'xdg-open "{caminho}" >/dev/null 2>&1 &')
    except Exception as e:
        print(f"AVISO: não abriu {caminho.name}: {e}")


# ------------------------------------------------------------------------------------- teste sem janela
def _memoria_mb():
    try:
        import psutil
        return psutil.Process().memory_info().rss / 2**20
    except ImportError:
        return float("nan")


def escolher_quadros(historico, n, janela=1.5):
    """n quadros espalhados no último `janela` segundos (o último é o mais recente)."""
    if n <= 1 or not historico:
        return [historico[-1][1]] if historico else []
    t_fim = historico[-1][0]
    recentes = [q for t, q in historico if t_fim - t <= janela]
    idx = np.linspace(0, len(recentes) - 1, min(n, len(recentes))).round().astype(int)
    return [recentes[i] for i in sorted(set(idx))]


def teste_estabilidade(cap, modelo, args):
    """Loop da demo sem janela: inferência contínua + 1 peça gerada por minuto; imprime FPS e memória."""
    t0 = t_rel = time.time()
    n = n_rel = 0
    mem0 = _memoria_mb()
    pecas = 0
    try:
        while time.time() - t0 < args.teste_estabilidade:
            img = cap.ler()
            if img is None:
                continue
            modelo.predict(img, conf=args.conf_ao_vivo, **infer.kwargs_predict(args.imgsz))
            n += 1; n_rel += 1
            if time.time() - t_rel >= 60:
                try:
                    gerar_peca(img, args); pecas += 1
                except Exception as e:
                    print(f"  peça falhou nesta imagem: {e}")
                print(f"[{(time.time() - t0) / 60:4.1f} min] FPS {n_rel / (time.time() - t_rel):5.1f} | memória {_memoria_mb():7.1f} MB "
                      f"(início {mem0:.1f}) | peças geradas {pecas}", flush=True)
                t_rel, n_rel = time.time(), 0
    finally:
        cap.parar()
    print(f"OK: {n} quadros em {(time.time() - t0) / 60:.1f} min, FPS médio {n / (time.time() - t0):.1f}, "
          f"memória {mem0:.0f} -> {_memoria_mb():.0f} MB, {pecas} peças")


# ------------------------------------------------------------------------------------- principal
def main():
    ap = argparse.ArgumentParser(description="ScanParts – demo ao vivo")
    ap.add_argument("--source", default="0", help="0 (webcam), URL do DroidCam, csi (Jetson), video.mp4 ou pasta de imagens")
    ap.add_argument("--fallback", default=str(RAIZ / "demo_imagens"), help="usado se a fonte principal falhar")
    ap.add_argument("--backend", default="auto", choices=["auto", "openvino", "torch", "tensorrt"],
                    help="auto: tensorrt no Jetson, openvino no PC")
    ap.add_argument("--csi-saida", default="1640x1232",
                    help="Jetson: tamanho que o hardware entrega da IMX219 (o sensor captura em 3280x2464)")
    ap.add_argument("--device", default="AUTO", choices=["GPU", "CPU", "AUTO"])
    ap.add_argument("--imgsz", type=int, default=640, help="entrada do modelo ao vivo (não muda a captura)")
    ap.add_argument("--conf", type=float, default=0.35, help="confiança para gerar a peça (igual ao comando desenhar)")
    ap.add_argument("--conf-ao-vivo", type=float, default=0.25, help="confiança por quadro ao vivo (o rastreador filtra)")
    ap.add_argument("--nome", default="Peça")
    ap.add_argument("--espessura", type=float, default=3.0)
    ap.add_argument("--largura-mm", type=float, default=None,
                    help="MAIOR medida da peça no paquímetro (mm). Com a câmera calibrada, serve de conferência")
    ap.add_argument("--calibrar-mm", type=float, default=None,
                    help="calibra a escala: ponha uma peça de MAIOR medida conhecida (mm) e aperte s. Vale enquanto "
                         "a altura da câmera não mudar; depois as peças saem em mm sem paquímetro")
    ap.add_argument("--sem-abrir", action="store_true", help="não abre o PDF e a peça 3D depois do 's'")
    ap.add_argument("--quadros", type=int, default=5,
                    help="quantos quadros do último 1,5 s a tecla s junta (furos por maioria, forma por votação); 1 = só o atual")
    ap.add_argument("--sem-regularizar", action="store_true",
                    help="desenho fiel à foto: sem aplicar simetria nem agrupar os diâmetros dos furos")
    ap.add_argument("--sem-forma-ia", action="store_true",
                    help="não usa o modelo de forma treinado (volta para segmentação clássica/FastSAM)")
    ap.add_argument("--janela", action="store_true", help="começa em janela em vez de tela cheia")
    ap.add_argument("--teste-estabilidade", type=float, default=0, metavar="SEG",
                    help="roda SEG segundos sem janela, registrando FPS e memória (teste dos 10 minutos)")
    args = ap.parse_args()

    if args.backend == "auto":
        args.backend = "tensorrt" if Path("/etc/nv_tegra_release").exists() else "openvino"
    camera.CSI_SAIDA = tuple(int(v) for v in args.csi_saida.lower().split("x"))
    infer.configurar(args.backend, args.device)
    print(f"Backend: {args.backend} | device: {args.device}")
    t0 = time.time()
    modelo = infer.yolo(RAIZ / "ia" / "modelos" / "furos_v1.pt", args.imgsz)
    infer.aquecer(modelo, args.imgsz, 5)
    from scanparts import desenho
    infer.aquecer(infer.yolo(desenho.MODELO_FUROS, 1280), 1280, 2)
    infer.aquecer(infer.fastsam(desenho.MODELO_SAM, 1024), 1024, 1)
    desenho.USAR_FORMA = not args.sem_forma_ia
    if desenho.USAR_FORMA and desenho.MODELO_FORMA.exists():
        infer.aquecer(infer.yolo_seg(desenho.MODELO_FORMA, 640), 640, 2)
        print("Forma: modelo treinado com fotos da peça (forma_v1.pt)")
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

    rastreador = RastreadorFuros(conf_novo=args.conf)
    forma = FormaAoVivo()
    forma.start()

    cv2.namedWindow(JANELA, cv2.WINDOW_NORMAL)
    cheia = not args.janela
    if cheia:
        cv2.setWindowProperty(JANELA, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)

    fps, t_ant, msg, msg_ate = 0.0, time.time(), None, 0
    historico = deque(maxlen=20)           # um quadro a cada 0,1 s dos últimos 2 s (para a tecla s usar vários)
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
                r = modelo.predict(img, conf=args.conf_ao_vivo, **infer.kwargs_predict(args.imgsz))[0]
                from scanparts.desenho import filtrar_furos
                cx_ok, cf_ok = filtrar_furos(img, r.boxes.xyxy.tolist(), r.boxes.conf.tolist())
                rastreador.atualizar(cx_ok.tolist(), cf_ok.tolist())
            except Exception as e:      # quadro ruim: pula e continua
                print(f"AVISO: quadro ignorado ({e})")
                continue
            if not historico or time.time() - historico[-1][0] >= 0.1:
                historico.append((time.time(), img))
            trilhas = rastreador.confirmados()
            forma.enviar(img, [t["caixa"] for t in trilhas])
            agora = time.time()
            inst = 1.0 / max(agora - t_ant, 1e-6)
            fps = 0.9 * fps + 0.1 * inst if fps else inst
            t_ant = agora
            tela = desenhar_overlay(img.copy(), trilhas, forma.contorno, fps, desc, msg if agora < msg_ate else None, forma.cortada,
                                    forma.aberturas if forma.contorno is not None else ())
            cv2.imshow(JANELA, tela)
            k = cv2.waitKey(1) & 0xFF
            if k in (ord("q"), 27):
                break
            if k == ord("f"):
                cheia = not cheia
                cv2.setWindowProperty(JANELA, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN if cheia else cv2.WINDOW_NORMAL)
            if k == ord("s"):
                cv2.imshow(JANELA, desenhar_overlay(img.copy(), trilhas, forma.contorno, fps, desc, "Gerando a peca..."))
                cv2.waitKey(1)
                try:
                    pasta, res = gerar_peca(img, args, escolher_quadros(historico, args.quadros))
                    folha = cv2.imread(str(pasta / "desenho_tecnico.png"))
                    cv2.namedWindow("Desenho técnico", cv2.WINDOW_NORMAL)
                    cv2.imshow("Desenho técnico", folha)
                    if not args.sem_abrir:
                        abrir_fusion()
                        abrir_arquivo(pasta / "desenho_tecnico.pdf")
                    msg = res.get("conferencia_escala") or f"Peca gerada: capturas/{pasta.name}  ({len(res['furos'])} furos, {len(res.get('aberturas', []))} aberturas) - PDF, DXF, STL e Fusion"
                    print(msg)
                except Exception as e:
                    traceback.print_exc()
                    msg = ("Peca cortada: afaste a camera e tente de novo" if "cortada" in str(e)
                           else "Nao deu para gerar a peca desta imagem (veja o terminal). Ajuste posicao/luz e tente de novo.")
                msg_ate = time.time() + 6
    finally:
        forma.rodando = False
        cap.parar()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
