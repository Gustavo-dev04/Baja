"""Fonte de imagens selecionável, com captura em thread e fila de tamanho 1 (sempre o quadro mais novo).

    --source csi            IMX219 no Jetson (GStreamer de captura.py, sem mudança)
    --source 0              webcam 0 (Windows: DirectShow + MJPG 1280x720)
    --source video.mp4      arquivo de vídeo (repete em loop)
    --source pasta/         pasta de imagens (gira entre elas, fallback da demo)
"""
from __future__ import annotations

import platform
import queue
import threading
import time
from pathlib import Path

import cv2

EXT_IMG = {".jpg", ".jpeg", ".png", ".bmp"}


class FonteImagens:
    """Pasta ou imagem única: devolve uma imagem por vez, trocando a cada `intervalo_s`."""

    def __init__(self, caminho, intervalo_s=4.0):
        p = Path(caminho)
        self.arquivos = sorted(f for f in p.iterdir() if f.suffix.lower() in EXT_IMG) if p.is_dir() else [p]
        if not self.arquivos:
            raise RuntimeError(f"Nenhuma imagem em {p}")
        self.intervalo_s, self.i, self.t0, self.atual = intervalo_s, 0, time.time(), None

    def read(self):
        if self.atual is None or time.time() - self.t0 > self.intervalo_s:
            self.atual = cv2.imread(str(self.arquivos[self.i % len(self.arquivos)]))
            self.i += 1
            self.t0 = time.time()
            time.sleep(0.0)
        else:
            time.sleep(0.03)
        return self.atual is not None, None if self.atual is None else self.atual.copy()

    def release(self):
        pass


CSI_SAIDA = (1640, 1232)      # demo --csi-saida muda


class FonteCSI:
    """VideoCapture da IMX219 + correção de cor (tom roxo do módulo grande-angular) em cada quadro."""

    def __init__(self, cap, cor):
        self.cap, self.cor = cap, cor

    def isOpened(self):
        return self.cap.isOpened()

    def read(self):
        ok, img = self.cap.read()
        return (ok, self.cor(img)) if ok and img is not None else (ok, img)

    def release(self):
        self.cap.release()


# modos do sensor tentados em ordem (o driver de cada JetPack/módulo aceita modos diferentes); None = deixa o driver escolher
# IMX219: 1640x1232 (binning 2x2) e 3280x2464 usam o SENSOR INTEIRO (lente de 120° toda); 1920x1080 e 1280x720 são
# RECORTES do centro (a peça parece "perto demais"). Binning também tira ruído com pouca luz.
MODOS_CSI = [(1640, 1232, 30), (3280, 2464, 21), (1920, 1080, 30), None, (1280, 720, 60)]


def abrir_csi():
    """IMX219: tenta os modos do sensor até um entregar imagem (espera até 3 s pelo 1º quadro de cada)."""
    from .captura import CorAoVivo, pipeline_gstreamer
    tentativas = []
    for modo in MODOS_CSI:
        if modo:
            w, h, fps = modo
            # só reduz no hardware o modo cheio 4:3 (o tamanho de saída tem a mesma proporção; 1080p vai direto)
            saida = CSI_SAIDA if w > 2000 and abs(w / h - CSI_SAIDA[0] / CSI_SAIDA[1]) < 0.02 else None
            pipe = pipeline_gstreamer(largura=w, altura=h, fps=fps, saida=saida)
        else:
            pipe = ("nvarguscamerasrc ! nvvidconv ! video/x-raw, format=BGRx ! videoconvert ! "
                    "video/x-raw, format=BGR ! appsink drop=1 max-buffers=1 sync=false")
        cap = cv2.VideoCapture(pipe, cv2.CAP_GSTREAMER)
        img, t0 = None, time.time()
        while cap.isOpened() and time.time() - t0 < 3.0:
            ok, img = cap.read()
            if ok and img is not None:
                break
            img = None
            time.sleep(0.05)
        if img is not None:
            print(f"Câmera CSI: modo {modo or 'padrão do driver'} -> {img.shape[1]}x{img.shape[0]}")
            return FonteCSI(cap, CorAoVivo()), f"IMX219 (CSI) {img.shape[1]}x{img.shape[0]}"
        cap.release()
        tentativas.append(str(modo or "padrão"))
        time.sleep(1.5)                     # o nvargus-daemon precisa de um tempo entre aberturas
    raise RuntimeError("A câmera CSI não entregou imagem nos modos " + ", ".join(tentativas) +
                       ". Rode: sudo systemctl restart nvargus-daemon  e confira o cabo.")


def abrir(source: str, largura=1280, altura=720):
    """Abre a fonte e devolve (objeto com read()/release(), descrição). Lança RuntimeError se não abrir."""
    s = str(source)
    if s.lower() == "csi":
        return abrir_csi()
    elif s.isdigit():
        idx = int(s)
        if platform.system() == "Windows":
            cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        else:
            cap = cv2.VideoCapture(idx)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, largura)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, altura)
        desc = f"webcam {idx}"
    elif Path(s).is_dir() or Path(s).suffix.lower() in EXT_IMG:
        return FonteImagens(s), f"imagens: {s}"
    else:
        cap = cv2.VideoCapture(s)
        desc = f"vídeo: {s}"
    if not cap.isOpened():
        cap.release()
        raise RuntimeError(f"Não abriu a fonte '{s}'")
    ok, img = cap.read()
    if not ok or img is None:
        cap.release()
        raise RuntimeError(f"A fonte '{s}' abriu, mas não entregou imagem")
    return cap, desc


class CapturaThread:
    """Lê a fonte numa thread separada; a fila de tamanho 1 descarta quadros velhos (a tela não atrasa)."""

    def __init__(self, fonte, loop_video=True):
        self.fonte, self.loop_video = fonte, loop_video
        self.fila = queue.Queue(maxsize=1)
        self.rodando = True
        self.falhas = 0
        self.t = threading.Thread(target=self._loop, daemon=True)
        self.t.start()

    def _loop(self):
        while self.rodando:
            ok, img = self.fonte.read()
            if not ok or img is None:
                self.falhas += 1
                if self.loop_video and hasattr(self.fonte, "set"):
                    self.fonte.set(cv2.CAP_PROP_POS_FRAMES, 0)   # vídeo acabou: volta ao início
                time.sleep(0.02)
                continue
            self.falhas = 0
            if self.fila.full():
                try:
                    self.fila.get_nowait()
                except queue.Empty:
                    pass
            self.fila.put(img)

    def ler(self, timeout=1.0):
        try:
            return self.fila.get(timeout=timeout)
        except queue.Empty:
            return None

    def parar(self):
        self.rodando = False
        self.t.join(timeout=1.0)
        self.fonte.release()
