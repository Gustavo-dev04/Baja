"""Captura com a IMX219 no Jetson (GStreamer nvarguscamerasrc), com exposição e ganho travados.

wbmode=1 (balanço de branco automático): com wbmode=0 a IMX219 sai roxa/magenta.
Os quadros descartados no início dão tempo para o balanço de branco estabilizar."""
from __future__ import annotations

import cv2


def pipeline_gstreamer(sensor=0, largura=3280, altura=2464, exposicao_us=None, ganho=None, fps=21, wbmode=1, saida=None):
    """saida=(w, h): o sensor captura em largura×altura e o nvvidconv (hardware do Jetson, não a CPU) reduz para w×h.
    Para o vídeo ao vivo: mesma imagem/campo de visão, ~4× menos pixels para a CPU converter e copiar."""
    extra = ""
    if exposicao_us:
        ns = int(exposicao_us * 1000)
        extra += f' exposuretimerange="{ns} {ns}" aelock=true'
    if ganho:
        extra += f' gainrange="{ganho} {ganho}"'
    return (f"nvarguscamerasrc sensor-id={sensor} wbmode={wbmode}{extra} ! "
            f"video/x-raw(memory:NVMM), width={largura}, height={altura}, framerate={fps}/1, format=NV12 ! "
            f"nvvidconv ! video/x-raw, {f'width={saida[0]}, height={saida[1]}, ' if saida else ''}format=BGRx ! "
            f"videoconvert ! video/x-raw, format=BGR ! appsink drop=1 max-buffers=1 sync=false")


def corrigir_cor(img):
    """Balanço de branco por software em dois pontos (preto e branco de cada canal).

    Corrige o tom roxo/magenta e o "véu" de módulos IMX219 grande-angulares sem arquivo de ajuste do ISP:
    o nível de preto de cada canal vira 0 (sombras neutras) e o metal claro vira cinza neutro."""
    import numpy as np
    f = img.astype(np.float32)
    cinza = f.mean(axis=2)
    pretos = np.array([np.percentile(f[..., k], 2) for k in range(3)])
    claros = (cinza > np.percentile(cinza, 85)) & (cinza < 240)
    if claros.sum() < 1000:
        return img
    brancos = np.array([f[..., k][claros].mean() for k in range(3)])
    faixa = np.maximum(brancos - pretos, 1.0)
    alvo = 210.0                      # metal claro fica em ~210: contraste cheio sem estourar
    ganhos = alvo / faixa
    if ganhos.max() > 2.0:                # foto escura: só equilibra as cores, sem amplificar o ruído
        ganhos *= 2.0 / ganhos.max()
    return np.clip((f - pretos) * ganhos, 0, 255).astype(np.uint8)


def capturar(sensor=0, largura=3280, altura=2464, exposicao_us=None, ganho=None, descartar=15, wbmode=1, corrigir=True):
    """Abre a câmera, descarta alguns quadros (exposição e balanço de branco estabilizam) e devolve uma foto BGR."""
    cap = cv2.VideoCapture(pipeline_gstreamer(sensor, largura, altura, exposicao_us, ganho, wbmode=wbmode), cv2.CAP_GSTREAMER)
    if not cap.isOpened():
        raise RuntimeError("Não abriu a câmera CSI. Confira o cabo de 22 pinos e rode: gst-launch-1.0 nvarguscamerasrc ! fakesink")
    img = None
    for _ in range(descartar + 1):
        ok, img = cap.read()
    cap.release()
    if img is None:
        raise RuntimeError("A câmera abriu, mas não entregou imagem.")
    return corrigir_cor(img) if corrigir else img


class CorAoVivo:
    """corrigir_cor para vídeo: os ganhos (que custam ~percentis da imagem) são recalculados só a cada `intervalo` s,
    numa versão pequena do quadro; em cada quadro só se aplica uma tabela (cv2.LUT, ~1 ms)."""

    def __init__(self, intervalo=1.5):
        import numpy as np
        self.np, self.intervalo, self.t, self.luts = np, intervalo, 0.0, None

    def _recalcular(self, img):
        np = self.np
        peq = cv2.resize(img, (320, 240), interpolation=cv2.INTER_AREA)
        corr = corrigir_cor(peq)
        if corr is peq:
            return
        luts = []
        for k in range(3):                 # ajusta a reta (preto, ganho) que corrigir_cor aplicou neste canal
            a, b = np.polyfit(peq[..., k].ravel().astype(np.float32), corr[..., k].ravel().astype(np.float32), 1)
            luts.append(np.clip(np.arange(256) * a + b, 0, 255).astype(np.uint8))
        self.luts = luts

    def __call__(self, img):
        import time
        if time.time() - self.t > self.intervalo:
            self.t = time.time()
            try:
                self._recalcular(img)
            except Exception:
                pass
        if self.luts is None:
            return img
        return cv2.merge([cv2.LUT(c, l) for c, l in zip(cv2.split(img), self.luts)])
