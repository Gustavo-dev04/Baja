"""Foto -> desenho técnico, sem calibração.

A IA faz o trabalho de visão:
  * YOLO11n treinado pela equipe (ia/modelos/furos_v1.pt) acha os furos;
  * YOLO11n-seg treinado com fotos da peça (ia/modelos/forma_v1.pt) recorta a FORMA; se faltar ou falhar,
    segmentação clássica (fundo liso) e por último o FastSAM. A máscara escolhida é a que contém os furos.
O resultado é a FORMA da peça e a POSIÇÃO/QUANTIDADE dos furos, em proporção.
Sem --largura-mm o desenho sai "sem escala" (maior dimensão = 100 un.); com ela, as cotas viram mm aproximados.
"""
from __future__ import annotations

import datetime as _dt
import math
from pathlib import Path

import cv2
import numpy as np

from .geometria import Polilinha, ajustar_retas_arcos, amostrar_entidades, desvio_maximo, segmentar_contorno
from .medicao import alinhar

RAIZ = Path(__file__).resolve().parent.parent
MODELO_FUROS = RAIZ / "ia" / "modelos" / "furos_v1.pt"
MODELO_SAM = RAIZ / "ia" / "modelos" / "FastSAM-s.pt"
MODELO_FORMA = RAIZ / "ia" / "modelos" / "forma_v1.pt"
USAR_FORMA = True          # demo --sem-forma-ia desliga


# ---------------------------------------------------------------------------------------------- visão (IA)
def _furos_yolo(img, modelo, conf):
    """Roda o YOLO em duas escalas (furos grandes e pequenos no quadro) e junta as caixas (NMS)."""
    from . import infer
    cx, cf = [], []
    for tam in (640, 1280):
        r = infer.yolo(modelo, tam).predict(img, conf=conf, **infer.kwargs_predict(tam))[0]
        cx += r.boxes.xyxy.tolist(); cf += r.boxes.conf.tolist()
    if not cx:
        return np.zeros((0, 4)), np.zeros(0)
    cx, cf = np.array(cx), np.array(cf)
    manter = cv2.dnn.NMSBoxes([[x0, y0, x1 - x0, y1 - y0] for x0, y0, x1, y1 in cx], cf.tolist(), conf, 0.3)
    manter = np.array(manter).reshape(-1)
    return cx[manter], cf[manter]


def filtrar_furos(img, caixas, confs, contraste_min=0.35, contraste_vazio=0.10, frac_lado_min=0.45, frac_pequeno=0.6):
    """Descarta caixas que não são furo, pelo contraste entre o miolo e o anel em volta (vale para furo escuro
    ou claro/contraluz):
      - caixa "vazia" (contraste < contraste_vazio): metal liso dos dois lados, cai sempre;
      - caixa pequena (< frac_pequeno do tamanho típico) com contraste < contraste_min: risco/brilho;
      - caixa minúscula (< frac_lado_min do tamanho típico)."""
    caixas = np.asarray(caixas, float).reshape(-1, 4)
    confs = np.asarray(confs, float).reshape(-1)
    if not len(caixas):
        return caixas, confs
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32) if img.ndim == 3 else img.astype(np.float32)
    H, W = g.shape
    lados = np.sqrt(np.maximum((caixas[:, 2] - caixas[:, 0]) * (caixas[:, 3] - caixas[:, 1]), 1))
    # tamanho de referência só das detecções confiantes: muitos falsos pequenos puxariam a mediana para baixo
    confiaveis = lados[confs >= 0.7]
    med = np.median(confiaveis if len(confiaveis) >= 3 else lados)
    manter = []
    for i, ((x0, y0, x1, y1), lado) in enumerate(zip(caixas, lados)):
        pequeno = len(caixas) >= 3 and lado < frac_pequeno * med
        if pequeno and lado < frac_lado_min * med:
            continue
        cx, cy, L = (x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0)
        a0, a1 = int(max(0, cx - L)), int(min(W, cx + L + 1))
        b0, b1 = int(max(0, cy - L)), int(min(H, cy + L + 1))
        if a1 - a0 < 3 or b1 - b0 < 3:
            continue
        sub = g[b0:b1, a0:a1]
        yy, xx = np.mgrid[b0:b1, a0:a1]
        d = np.hypot(xx - cx, yy - cy)
        miolo = sub[d < 0.3 * L]
        anel = sub[(d > 0.65 * L) & (d < 1.0 * L)]
        if miolo.size == 0 or anel.size == 0:
            continue
        ref = float(np.median(anel))
        contraste = abs(ref - float(miolo.mean())) / max(ref, 1.0)
        if contraste < contraste_vazio or (pequeno and contraste < contraste_min):
            continue
        manter.append(i)
    return _sem_duplicatas(caixas[manter], confs[manter])


def _sem_duplicatas(caixas, confs, frac=0.5):
    """Furos de verdade não se sobrepõem: caixa com mais da metade da área dentro de outra é duplicata
    (ex.: caixinha na borda de um furo). Fica a de maior confiança."""
    if len(caixas) < 2:
        return caixas, confs
    area = (caixas[:, 2] - caixas[:, 0]) * (caixas[:, 3] - caixas[:, 1])
    fora = set()
    for i in np.argsort(-confs):
        if i in fora:
            continue
        for j in range(len(caixas)):
            if j == i or j in fora:
                continue
            w = min(caixas[i, 2], caixas[j, 2]) - max(caixas[i, 0], caixas[j, 0])
            h = min(caixas[i, 3], caixas[j, 3]) - max(caixas[i, 1], caixas[j, 1])
            if w > 0 and h > 0 and w * h > frac * min(area[i], area[j]):
                fora.add(j)
    ok = [k for k in range(len(caixas)) if k not in fora]
    return caixas[ok], confs[ok]


def toca_borda(contorno_px, shape, margem=3):
    """True se a peça encosta na borda da imagem (cortada: não dá para tirar a forma)."""
    H, W = shape[:2]
    c = np.asarray(contorno_px)
    return bool(c[:, 0].min() <= margem or c[:, 1].min() <= margem or c[:, 0].max() >= W - 1 - margem or c[:, 1].max() >= H - 1 - margem)


def _fundo_lab(img, cheia):
    """Cor do fundo logo em volta da peça (faixa fora da máscara). Devolve (dist, limiar): dist = quanto cada pixel
    difere do fundo (L com meio peso: a vinheta da câmera muda mais o brilho que a cor). None se não der para separar."""
    a = cheia.sum() / 255
    if a < 400:
        return None
    lab = cv2.cvtColor(cv2.GaussianBlur(img, (5, 5), 0), cv2.COLOR_BGR2LAB).astype(np.float32)
    r1, r2 = int(max(3, 0.03 * math.sqrt(a))), int(max(8, 0.08 * math.sqrt(a)))
    el = lambda r: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    anel = (cv2.dilate(cheia, el(r2)) > 0) & ~(cv2.dilate(cheia, el(r1)) > 0)
    if anel.sum() < 200:
        return None
    cor = np.median(lab[anel], axis=0)
    dif = lab - cor
    dist = np.sqrt((0.5 * dif[..., 0]) ** 2 + dif[..., 1] ** 2 + dif[..., 2] ** 2)
    limiar = float(np.clip(2.0 * np.percentile(dist[anel], 80), 8, 22))
    dentro = cv2.erode(cheia, el(r1)) > 0
    # a peça (o metal, não as janelas) tem que diferir do fundo; senão não dá para separar
    if dentro.sum() < 100 or (dist[dentro] > 1.5 * limiar).mean() < 0.3:
        return None
    return dist, limiar


def _aberturas(img, cheia, caixas=(), fundo=None):
    """Aberturas internas que NÃO são furos redondos (janelas de engrenagem, rasgos, recortes): regiões dentro da peça
    com a cor do fundo. Devolve (contornos px das aberturas, caixas de aberturas redondas = furos que a IA perdeu)."""
    fundo = fundo or _fundo_lab(img, cheia)
    if fundo is None:
        return [], np.zeros((0, 4))
    dist, limiar = fundo
    a = cheia.sum() / 255
    e = int(max(3, 0.012 * math.sqrt(a)))
    el = lambda r: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    dentro = cv2.erode(cheia, el(e)) > 0
    cand = (dist < limiar) & dentro
    caixas = np.asarray(caixas, float).reshape(-1, 4)
    for x0, y0, x1, y1 in caixas:                        # furos redondos já são da IA
        m = 0.25 * max(x1 - x0, y1 - y0)
        cand[int(max(0, y0 - m)):int(y1 + m) + 1, int(max(0, x0 - m)):int(x1 + m) + 1] = False
    k = int(max(2, 0.006 * math.sqrt(a)))
    u = cv2.morphologyEx(cand.astype(np.uint8) * 255, cv2.MORPH_OPEN, el(k))
    u = cv2.morphologyEx(u, cv2.MORPH_CLOSE, el(k))
    lado = np.median(np.sqrt((caixas[:, 2] - caixas[:, 0]) * (caixas[:, 3] - caixas[:, 1]))) if len(caixas) else 0
    area_min = max(0.002 * a, (1.2 * lado) ** 2 * 0.785)
    borda = dentro & ~(cv2.erode(dentro.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0)
    abert, redondas = [], []
    for c in cv2.findContours(u, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]:
        area = cv2.contourArea(c)
        if area < area_min or area > 0.6 * a:
            continue
        m = np.zeros_like(u); cv2.drawContours(m, [c], -1, 255, 2)
        if (m.astype(bool) & borda).sum() > 0.15 * len(c):   # encosta na borda da peça: é reentrância, não abertura
            continue
        # em volta de uma abertura de verdade tem material da peça (não fundo nem uma máscara que vazou)
        mc = np.zeros_like(u); cv2.drawContours(mc, [c], -1, 255, -1)
        faixa = (cv2.dilate(mc, el(2 * e)) > 0) & (mc == 0)
        if (dist[faixa] > 1.5 * limiar).mean() < 0.7:
            continue
        per = cv2.arcLength(c, True)
        x, y, w, h = cv2.boundingRect(c)
        if 4 * math.pi * area / per ** 2 > 0.85 and max(w, h) < 1.3 * min(w, h):
            redondas.append((x, y, x + w, y + h))            # abertura redonda = furo (vai para a tabela de furos)
            continue
        abert.append(_suavizar(c.reshape(-1, 2).astype(float), frac=0.003))
    return abert, np.array(redondas, float).reshape(-1, 4)


def _tirar_sombra(img, cheia, caixas=()):
    """Tira da máscara a sombra (e a parede lateral) colada na peça: região escura, bem mais escura que o metal,
    ligada à borda da máscara. Os furos também são escuros, mas ficam no miolo e não encostam na borda."""
    g = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (5, 5), 0).astype(np.float32)
    dentro = cheia > 0
    livre = dentro.copy()
    fundo = _fundo_lab(img, cheia)
    if fundo is not None:                                # janelas da peça mostram o fundo: não é metal nem sombra
        livre &= ~(fundo[0] < fundo[1])
    for x0, y0, x1, y1 in caixas:                       # furos não contam como metal nem como sombra
        m = 0.15 * max(x1 - x0, y1 - y0)
        livre[int(max(0, y0 - m)):int(y1 + m) + 1, int(max(0, x0 - m)):int(x1 + m) + 1] = False
    if livre.sum() < 100:
        return cheia
    nivel = np.median(g[livre])                          # brilho típico do metal
    escuro = ((g < 0.55 * nivel) & livre).astype(np.uint8) * 255
    escuro = cv2.morphologyEx(escuro, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    e = int(max(2, 0.015 * math.sqrt(dentro.sum())))    # faixa da borda proporcional ao tamanho da peça
    borda = dentro & ~(cv2.erode(cheia, np.ones((2 * e + 1, 2 * e + 1), np.uint8)) > 0)
    n, rot = cv2.connectedComponents(escuro)
    tirar = np.isin(rot, np.unique(rot[borda & (rot > 0)]))
    if not tirar.any():
        return cheia
    nova = (dentro & ~tirar).astype(np.uint8) * 255
    d = int(max(2, 0.008 * math.sqrt(nova.sum() / 255)))
    nova = cv2.morphologyEx(nova, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * d + 1, 2 * d + 1)))
    cs, _ = cv2.findContours(nova, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cs:
        return cheia
    cheia2 = np.zeros_like(cheia)
    cv2.drawContours(cheia2, [max(cs, key=cv2.contourArea)], -1, 255, -1)
    # segurança: se comeu demais ou deixou furo de fora, fica a máscara original
    centros = [((x0 + x1) / 2, (y0 + y1) / 2) for x0, y0, x1, y1 in caixas]
    fora = sum(cheia2[int(y), int(x)] == 0 for x, y in centros)
    if cheia2.sum() < 0.6 * cheia.sum() or fora > 0:
        return cheia
    return cheia2


def _mascara_fundo(img, centros, caixas):
    """Segmentação clássica para fundo liso (folha sulfite, mesa lisa): o fundo é estimado pela borda da imagem e a
    peça é o que difere dele em cor ou em textura (riscos do metal). Mais estável que o FastSAM nesse cenário.
    Devolve a máscara preenchida, ou None se o fundo não for liso ou o resultado não convencer."""
    H, W = img.shape[:2]
    lab = cv2.cvtColor(cv2.GaussianBlur(img, (5, 5), 0), cv2.COLOR_BGR2LAB).astype(np.float32)
    b = max(4, int(0.03 * min(H, W)))
    borda = np.zeros((H, W), bool)
    borda[:b] = borda[-b:] = True
    borda[:, :b] = borda[:, -b:] = True
    fundo = np.median(lab[borda], axis=0)
    dist = np.linalg.norm(lab - fundo, axis=2)
    if (dist[borda] < 20).mean() < 0.6:          # borda variada (madeira, mesa com objetos): não é fundo liso
        return None
    ruido = np.percentile(dist[borda], 90)
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    hp = g - cv2.GaussianBlur(g, (0, 0), 3)
    tex = np.sqrt(cv2.blur(hp * hp, (9, 9)))
    tex_ref = np.percentile(tex[borda], 90)
    fg = (dist > max(12, 2.0 * min(ruido, 15))) | (tex > max(3, 1.8 * tex_ref))
    lados = np.sqrt(np.prod(np.asarray(caixas, float).reshape(-1, 4)[:, 2:] - np.asarray(caixas, float).reshape(-1, 4)[:, :2], axis=1))
    L = np.median(lados) if len(lados) else 0.03 * min(H, W)
    k = max(3, int(0.35 * L)) | 1
    el = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    fg = cv2.morphologyEx(fg.astype(np.uint8) * 255, cv2.MORPH_CLOSE, el)
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, el)
    # preenche os buracos (furos, que são escuros) antes de ver qual pedaço contém os furos
    fora = np.zeros((H + 4, W + 4), np.uint8)
    pad = cv2.copyMakeBorder(fg, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
    cv2.floodFill(pad, fora, (0, 0), 128)
    fg = np.where(pad[1:-1, 1:-1] == 128, 0, 255).astype(np.uint8)
    n, rot = cv2.connectedComponents(fg)
    if n <= 1 or not len(centros):
        return None
    votos = np.bincount([rot[int(y), int(x)] for x, y in centros], minlength=n)
    votos[0] = 0
    if votos.max() < 0.9 * len(centros):          # a peça tem que conter (quase) todos os furos
        return None
    m = (rot == int(votos.argmax())).astype(np.uint8) * 255
    cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    c = max(cs, key=cv2.contourArea)
    if not (0.005 < cv2.contourArea(c) / (H * W) < 0.7):
        return None
    cheia = np.zeros_like(m)
    cv2.drawContours(cheia, [c], -1, 255, -1)
    return cheia


def _mascara_ia(img, centros, conf=0.82):
    """Máscara do modelo de forma treinado (YOLO11n-seg, classe 'peca'): a que contém mais furos. None se não achar.
    conf alta: o modelo só conhece a peça do projeto (~0,9 nela); outra peça (~0,6-0,8) cai nos métodos gerais."""
    if not (USAR_FORMA and MODELO_FORMA.exists()):
        return None
    from . import infer
    r = infer.yolo_seg(MODELO_FORMA, 640)(img, conf=conf, retina_masks=True, **infer.kwargs_predict(640))[0]
    if r.masks is None or not len(r.masks):
        return None
    H, W = img.shape[:2]
    melhor = None
    for mk, cf in zip(r.masks.data.cpu().numpy(), r.boxes.conf.cpu().numpy()):
        u = (cv2.resize(mk, (W, H), interpolation=cv2.INTER_LINEAR) > 0.5).astype(np.uint8) * 255 if mk.shape != (H, W) \
            else (mk > 0.5).astype(np.uint8) * 255
        cs, _ = cv2.findContours(u, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not cs:
            continue
        cheia = np.zeros_like(u)
        cv2.drawContours(cheia, [max(cs, key=cv2.contourArea)], -1, 255, -1)
        dentro = sum(cheia[min(H - 1, int(y)), min(W - 1, int(x))] > 0 for x, y in centros) if len(centros) else 0
        if melhor is None or (dentro, cf) > melhor[:2]:
            melhor = (dentro, float(cf), cheia)
    if melhor is None:
        return None
    if len(centros) >= 3 and melhor[0] < 0.7 * len(centros):
        return None                     # deixou furos de fora: não confia
    area = melhor[2].mean() / 255
    if not 0.005 <= area <= 0.7:
        return None
    return melhor[2]


def _refinar_borda(img, cheia, modelo_sam, iou_min=0.85):
    """A máscara do modelo de forma sai de uma grade grossa (perde dente de engrenagem, canto vivo). O FastSAM, com a
    CAIXA dessa máscara como pista, recorta a borda fina. Só troca se as duas concordarem (IoU alto)."""
    try:
        from . import infer
        H, W = cheia.shape[:2]
        x, y, w, h = cv2.boundingRect(cheia)
        m = int(0.08 * max(w, h))
        caixa = [max(0, x - m), max(0, y - m), min(W - 1, x + w + m), min(H - 1, y + h + m)]
        r = infer.fastsam(modelo_sam, 1024)(img, bboxes=[caixa], conf=0.25, iou=0.8, retina_masks=True,
                                            **infer.kwargs_predict(1024))[0]
        if r.masks is None or not len(r.masks):
            return cheia
        mk = (r.masks.data[0].cpu().numpy() > 0.5).astype(np.uint8) * 255
        if mk.shape != (H, W):
            mk = cv2.resize(mk, (W, H), interpolation=cv2.INTER_NEAREST)
        cs, _ = cv2.findContours(mk, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        if not cs:
            return cheia
        fina = np.zeros_like(cheia)
        cv2.drawContours(fina, [max(cs, key=cv2.contourArea)], -1, 255, -1)
        a, b = fina > 0, cheia > 0
        return fina if (a & b).sum() / max((a | b).sum(), 1) >= iou_min else cheia
    except Exception:
        return cheia


def _mascara_peca(img, modelo_sam, centros, caixas=(), refinar=False):
    """Máscara da peça. 1º o modelo de forma treinado com fotos da peça; depois a segmentação clássica (fundo liso);
    por último o FastSAM, escolhendo a máscara que (já preenchida) contém mais furos.
    refinar=True (desenho): a borda do modelo de forma é refeita fina pelo FastSAM (dentes, cantos)."""
    try:
        cheia = _mascara_ia(img, centros)
    except Exception:
        cheia = None
    if cheia is not None:
        if refinar:
            cheia = _refinar_borda(img, cheia, modelo_sam)
        # o modelo já aprendeu a deixar a sombra de fora. Encostando na borda, a peça está cortada de verdade:
        # devolve assim mesmo (quem chama avisa "afaste a câmera"); os outros métodos só piorariam.
        return _acabar_mascara(img, cheia, caixas, sombra=False)
    cheia = _mascara_fundo(img, centros, caixas)
    if cheia is not None:
        contorno, cheia2 = _acabar_mascara(img, cheia, caixas)
        if not toca_borda(contorno, img.shape):      # (a sombra já saiu; se ainda encosta, tenta o FastSAM)
            return contorno, cheia2
    from . import infer
    s = infer.fastsam(modelo_sam, 1024)(img, conf=0.3, iou=0.8, retina_masks=True, **infer.kwargs_predict(1024))[0]
    if s.masks is None:
        raise RuntimeError("A segmentação não encontrou nenhum objeto na foto.")
    candidatos = []
    for mk in s.masks.data.cpu().numpy().astype(bool):
        area = mk.mean()
        if area < 0.005 or area > 0.7:
            continue
        u = mk.astype(np.uint8) * 255
        cs, _ = cv2.findContours(u, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cheia = np.zeros_like(u)
        cv2.drawContours(cheia, [max(cs, key=cv2.contourArea)], -1, 255, -1)
        dentro = sum(cheia[int(y), int(x)] > 0 for x, y in centros) if len(centros) else 0
        # a peça tem que conter as caixas dos furos inteiras (um pedaço de reflexo não contém)
        cobre = np.mean([(cheia[int(y0):int(y1) + 1, int(x0):int(x1) + 1] > 0).mean() for x0, y0, x1, y1 in caixas]) if len(caixas) else 1.0
        cs2, _ = cv2.findContours(cheia, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        inteira = not toca_borda(max(cs2, key=cv2.contourArea).reshape(-1, 2), cheia.shape)
        candidatos.append((dentro, cobre >= 0.8 and inteira, cheia.mean() / 255, cheia))
    if not candidatos:
        raise RuntimeError("Nenhuma máscara compatível com a peça.")
    # mais furos dentro e cobrindo a região dos furos; entre essas, a MENOR (a peça, não o prato/mesa embaixo dela)
    mx = max(c[0] for c in candidatos)
    bons = [c for c in candidatos if c[0] == mx and c[1]] or [c for c in candidatos if c[0] == mx]
    escolhida = min(bons, key=lambda c: c[2])
    if len(centros) >= 3 and escolhida[0] < 0.5 * len(centros):
        raise RuntimeError("Não achei a forma da peça nesta imagem (a segmentação deixou a maioria dos furos de fora).")
    return _acabar_mascara(img, escolhida[3], caixas)


def _acabar_mascara(img, cheia, caixas, sombra=True):
    """Tira a sombra, limpa vazamentos finos e devolve (contorno suavizado, máscara)."""
    if sombra:
        cheia = _tirar_sombra(img, cheia, caixas)
    # limpa "vazamentos" finos (sombra, reflexo) sem comer os cantos da peça
    d = int(max(3, 0.012 * math.sqrt(cheia.sum() / 255)))
    aberta = cv2.morphologyEx(cheia, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * d + 1, 2 * d + 1)))
    # vazamento é 1 ou 2 pedaços; dezenas de pedacinhos em volta são dentes/serrilhado da peça: não tira
    n, rot, st, _ = cv2.connectedComponentsWithStats(((cheia > 0) & (aberta == 0)).astype(np.uint8))
    if n - 1 < 24:
        cheia = aberta
    else:                                   # muitos pedaços: tira só os grandes (vazamentos), deixa os dentes
        areas = st[1:, cv2.CC_STAT_AREA]
        grandes = 1 + np.flatnonzero(areas >= max(4 * d * d, 5 * np.median(areas)))
        cheia = np.where(np.isin(rot, grandes), 0, cheia).astype(np.uint8)
    cs, _ = cv2.findContours(cheia, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    return _suavizar_fiel(max(cs, key=cv2.contourArea).reshape(-1, 2).astype(float)), cheia


def _furos_geometria(img, cheia, caixas):
    """Completa a IA: círculos escuros dentro da peça que nenhuma caixa do YOLO cobre (furos de rosca, sombra...)."""
    g = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    dentro = cv2.erode(cheia, np.ones((9, 9), np.uint8)) > 0
    if dentro.sum() < 100:
        return np.zeros((0, 4))
    nivel = np.median(g[dentro])
    escuro = ((g < 0.55 * nivel) & dentro).astype(np.uint8) * 255
    escuro = cv2.morphologyEx(escuro, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    if len(caixas):
        lados = np.sqrt((caixas[:, 2] - caixas[:, 0]) * (caixas[:, 3] - caixas[:, 1]))
        amin, amax = (0.4 * lados.min()) ** 2, (2.5 * lados.max()) ** 2
    else:
        a = dentro.sum()
        amin, amax = 0.0003 * a, 0.03 * a
    # nunca menor que 3,5 % do tamanho da peça: vão entre dentes, risco e marca escura não viram furo
    _, _, bw, bh = cv2.boundingRect(cheia)
    amin = max(amin, (0.035 * max(bw, bh)) ** 2)
    novos = []
    for c in cv2.findContours(escuro, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)[0]:
        area = cv2.contourArea(c)
        if not (amin * 0.785 <= area <= amax * 0.785):
            continue
        per = cv2.arcLength(c, True)
        if per == 0 or 4 * math.pi * area / per ** 2 < 0.72:
            continue
        x, y, w, h = cv2.boundingRect(c)
        if max(w, h) > 1.6 * min(w, h):
            continue
        cx, cy = x + w / 2, y + h / 2
        if any(x0 <= cx <= x1 and y0 <= cy <= y1 for x0, y0, x1, y1 in caixas) or \
           any(x0 <= cx <= x1 and y0 <= cy <= y1 for x0, y0, x1, y1 in novos):
            continue
        novos.append((x, y, x + w, y + h))
    return np.array(novos, float).reshape(-1, 4)


def _suavizar_fiel(c):
    """Suaviza sem apagar detalhe fino de verdade (dentes de engrenagem, serrilhado): se a suavização normal mexe
    mais de 1 % do tamanho da peça no contorno, ela estava comendo forma -> só tira o serrilhado do pixel."""
    c = np.asarray(c, float)
    s = _suavizar(c)
    dev = np.percentile(np.hypot(*(s - c).T), 95)
    if dev > max(4.0, 0.01 * np.ptp(c, axis=0).max()):
        return _suavizar(c, sigma_px=1.5)
    return s


def _suavizar(c, frac=0.004, sigma_px=None):
    """Suaviza o contorno fechado (gaussiana circular, sigma = 0,4 % do perímetro): tira o serrilhado da máscara."""
    n = len(c)
    perim = np.sum(np.hypot(*np.diff(np.vstack([c, c[:1]]), axis=0).T))
    passo = max(perim / n, 1e-6)
    sigma = max(1.0, (sigma_px / passo) if sigma_px else frac * perim / passo)
    r = int(3 * sigma)
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2); k /= k.sum()
    ext = np.vstack([c[-r:], c, c[:r]])
    return np.c_[np.convolve(ext[:, 0], k, "valid"), np.convolve(ext[:, 1], k, "valid")]


def _fundir_quadros(quadros, modelo_furos, modelo_sam, conf, n_sam=3):
    """Vários quadros -> um resultado estável. Furos: só os que aparecem na maioria dos quadros (posição média).
    Forma: votação das máscaras do FastSAM. Os quadros são alinhados pelos furos (câmera que mexeu um pouco)."""
    ref = quadros[-1]
    dets = [filtrar_furos(q, *_furos_yolo(q, modelo_furos, conf)) for q in quadros]
    cr = _centros(dets[-1][0])
    lados_ref = np.sqrt(np.prod(dets[-1][0][:, 2:] - dets[-1][0][:, :2], axis=1)) if len(cr) else np.zeros(0)
    tol = 0.5 * np.median(lados_ref) if len(cr) else 0
    validos = []                                       # (índice, deslocamento em relação ao quadro de referência)
    for i, (cx, _) in enumerate(dets):
        if i == len(quadros) - 1:
            validos.append((i, np.zeros(2)))
            continue
        c = _centros(cx)
        if len(c) < 3 or len(cr) < 3:
            continue
        d = np.linalg.norm(c[:, None] - cr[None], axis=2)
        j = d.argmin(axis=1)
        par = d[np.arange(len(c)), j] <= 3 * tol      # aceita câmera que mexeu até ~1,5 furo
        if par.sum() < 3:
            continue
        desl = np.median(c[par] - cr[j[par]], axis=0)
        if np.median(np.linalg.norm(c[par] - desl - cr[j[par]], axis=1)) <= tol:
            validos.append((i, desl))
    # agrupa as caixas de todos os quadros válidos (já deslocadas para o referencial do último)
    todas = [(b - np.r_[dl, dl], cf) for i, dl in validos for b, cf in zip(*dets[i])]
    todas.sort(key=lambda t: -t[1])
    grupos = []
    for b, cf in todas:
        c = (b[:2] + b[2:]) / 2
        for g in grupos:
            if np.linalg.norm(c - g["c"]) <= tol and len(g["b"]) < len(validos):
                g["b"].append(b); g["cf"].append(cf); g["c"] = np.mean([(x[:2] + x[2:]) / 2 for x in g["b"]], axis=0)
                break
        else:
            grupos.append({"b": [b], "cf": [cf], "c": c})
    minimo = max(1, math.ceil(0.5 * len(validos) + 1e-9)) if len(validos) > 1 else 1
    bons = [g for g in grupos if len(g["b"]) >= minimo]
    caixas = np.array([np.median(g["b"], axis=0) for g in bons]).reshape(-1, 4)
    confs = np.array([np.mean(g["cf"]) for g in bons])
    caixas, confs = _sem_duplicatas(caixas, confs)
    # forma: FastSAM em até n_sam quadros (o último e os mais distantes dele), alinhados e votados
    outros = validos[:-1]
    if outros and n_sam > 1:
        idx = sorted(set(np.linspace(0, len(outros) - 1, min(n_sam - 1, len(outros))).round().astype(int)))
        outros = [outros[k] for k in idx]
    else:
        outros = []
    usar = [validos[-1]] + outros
    soma, n = np.zeros(ref.shape[:2], np.float32), 0
    for i, dl in usar:
        cx_i = caixas + np.r_[dl, dl]
        try:
            _, cheia_i = _mascara_peca(quadros[i], modelo_sam, _centros(cx_i), cx_i, refinar=True)
        except RuntimeError:
            continue
        M = np.float32([[1, 0, -dl[0]], [0, 1, -dl[1]]])
        soma += cv2.warpAffine(cheia_i, M, (ref.shape[1], ref.shape[0]), flags=cv2.INTER_NEAREST) > 0
        n += 1
    if n == 0:
        raise RuntimeError("A segmentação não encontrou a peça.")
    cheia = ((soma / n) >= 0.5).astype(np.uint8) * 255
    cs, _ = cv2.findContours(cheia, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    cheia = np.zeros_like(cheia)
    cv2.drawContours(cheia, [max(cs, key=cv2.contourArea)], -1, 255, -1)
    contorno = _suavizar_fiel(max(cs, key=cv2.contourArea).reshape(-1, 2).astype(float))
    info = {"quadros": len(quadros), "quadros_validos": len(validos), "mascaras_votadas": n,
            "furos_por_quadro": [len(d[0]) for d in dets]}
    return ref, caixas, confs, contorno, cheia, info


def _cheia(contorno_px, shape):
    m = np.zeros(shape[:2], np.uint8)
    cv2.drawContours(m, [contorno_px.astype(np.int32).reshape(-1, 1, 2)], -1, 255, -1)
    return m


def _metal_em_volta(cheia, caixa, fator=1.3):
    """Fração de um anel (fator × raio) em volta do furo que cai dentro da peça."""
    x0, y0, x1, y1 = caixa
    r, x, y = 0.25 * ((x1 - x0) + (y1 - y0)), (x0 + x1) / 2, (y0 + y1) / 2
    t = np.linspace(0, 2 * np.pi, 48, endpoint=False)
    H, W = cheia.shape[:2]
    px = np.clip((x + fator * r * np.cos(t)).astype(int), 0, W - 1)
    py = np.clip((y + fator * r * np.sin(t)).astype(int), 0, H - 1)
    return float((cheia[py, px] > 0).mean())


def _entidades(P):
    """Contorno (unidades do desenho) -> entidades CAD. Peça usinada com retas e arredondamentos: segmentar_contorno.
    Peça com arcos grandes/livres (ou se aquele desviar muito): retas + arcos de qualquer raio."""
    ents, info = segmentar_contorno(P, passo=0.4, raio_reta=200, min_reta=4.0, tol_arco=0.6, desvio_aceito=1.5)
    if info.get("tipo") == "retas_arcos" and not info.get("polilinhas") and info.get("desvio_max_mm", 9) <= 0.8:
        return ents, info
    ents2, info2 = ajustar_retas_arcos(P)
    if not info2["polilinhas"]:
        return ents2, info2
    return ents, info


def _centros(caixas):
    caixas = np.asarray(caixas, float).reshape(-1, 4)
    return np.c_[(caixas[:, 0] + caixas[:, 2]) / 2, (caixas[:, 1] + caixas[:, 3]) / 2]


# ---------------------------------------------------------------------------------------------- geometria
MODULOS = (0.5, 0.6, 0.7, 0.8, 1, 1.25, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10, 12, 16, 20)   # série ISO 54 (1ª escolha + usuais)


def _dentes(img, cheia):
    """Engrenagem: conta os dentes pela cor ao longo de anéis na faixa dos dentes (elipse ajustada = perspectiva).

    A máscara sozinha não resolve dente pequeno (~1 px de altura a 50 cm), mas a cor ao longo do anel alterna
    metal/fundo z vezes: o pico da FFT dá z. Só vale para peça quase redonda (dentes rasos); estrela e cruz ficam de
    fora pelo raio mínimo/máximo. Retorna (z, diâmetro externo em px) ou None."""
    cs = cv2.findContours(cheia, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    if not cs:
        return None
    c = max(cs, key=cv2.contourArea)
    if len(c) < 50:
        return None
    (cx, cy), (a, b), th = cv2.fitEllipse(c)
    ct, st = math.cos(math.radians(th)), math.sin(math.radians(th))
    d = c.reshape(-1, 2).astype(np.float64) - (cx, cy)          # contorno no referencial da elipse, normalizado
    u = (d[:, 0] * ct + d[:, 1] * st) / (a / 2)
    v = (-d[:, 0] * st + d[:, 1] * ct) / (b / 2)
    r = np.hypot(u, v)
    if np.percentile(r, 2) < 0.8 * np.percentile(r, 98):        # pontas fundas (estrela, cruz): não é engrenagem
        return None
    g = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)
    n = 4096
    t = np.linspace(0, 2 * np.pi, n, endpoint=False)
    melhor = None
    for esc in np.linspace(0.93, 0.995, 14):
        ex, ey = esc * a / 2 * np.cos(t), esc * b / 2 * np.sin(t)
        x = (cx + ex * ct - ey * st).astype(np.float32).reshape(1, -1)
        y = (cy + ex * st + ey * ct).astype(np.float32).reshape(1, -1)
        amo = cv2.remap(g, x, y, cv2.INTER_LINEAR).reshape(-1, 3)
        amo = amo - amo.mean(0)
        sinal = amo @ np.linalg.svd(amo, full_matrices=False)[2][0]   # direção de maior contraste (metal x fundo)
        F = np.abs(np.fft.rfft(sinal))
        k = 12 + int(np.argmax(F[12:400]))
        snr = F[k] / (np.median(F[12:400]) + 1e-9)
        if melhor is None or snr > melhor[1]:
            melhor = (k, snr)
    if melhor[1] < 25:
        return None
    return melhor[0], float(np.percentile(r, 98) * max(a, b))


def _modulo(de_mm, z):
    m = de_mm / (z + 2)
    padrao = min(MODULOS, key=lambda q: abs(q - m))
    return m, (padrao if abs(padrao - m) <= 0.08 * m else None)


def analisar(img, modelo_furos=MODELO_FUROS, modelo_sam=MODELO_SAM, conf=0.35, largura_mm=None, regularizar=True,
             mm_por_px=None):
    """img: uma foto, ou uma lista de quadros seguidos (mais estável: furos por maioria, forma por votação)."""
    fusao = None
    if isinstance(img, (list, tuple)):
        img, caixas, confs, contorno_px, cheia, fusao = _fundir_quadros(list(img), modelo_furos, modelo_sam, conf)
        centros = _centros(caixas)
    else:
        caixas, confs = _furos_yolo(img, modelo_furos, conf)
        caixas, confs = filtrar_furos(img, caixas, confs)
        centros = _centros(caixas)
        contorno_px, cheia = _mascara_peca(img, modelo_sam, centros, caixas, refinar=True)
    if toca_borda(contorno_px, img.shape):
        raise RuntimeError("A peça está cortada na imagem (encosta na borda). Afaste a câmera para a peça "
                           "inteira aparecer, com uma sobra de fundo em volta.")
    extras = _furos_geometria(img, cheia, caixas)
    if len(extras):
        caixas = np.vstack([caixas, extras]) if len(caixas) else extras
        confs = np.r_[confs, np.zeros(len(extras))]
        centros = np.c_[(caixas[:, 0] + caixas[:, 2]) / 2, (caixas[:, 1] + caixas[:, 3]) / 2]

    # aberturas internas que não são furos redondos (janelas de engrenagem, rasgos): o fundo aparece por dentro da peça
    try:
        abert_px, redondas = _aberturas(img, _cheia(contorno_px, img.shape), caixas)
    except Exception:
        abert_px, redondas = [], np.zeros((0, 4))
    if len(redondas):                                    # abertura redonda que a IA não marcou = furo
        caixas = np.vstack([caixas, redondas]) if len(caixas) else redondas
        confs = np.r_[confs, np.zeros(len(redondas))]
        centros = _centros(caixas)

    # só furos de verdade dentro da peça: em volta de um furo tem metal (anel em 1,3×raio quase todo dentro).
    # Caixa na borda (canto escuro, parede lateral, sombra) ou na beira de uma abertura fica metade fora e sai.
    dentro_px = _cheia(contorno_px, img.shape)
    for c in abert_px:
        cv2.drawContours(dentro_px, [c.astype(np.int32).reshape(-1, 1, 2)], -1, 0, -1)
    borda_px = contorno_px.astype(np.float32).reshape(-1, 1, 2)

    def longe_da_borda(cx):           # furo duvidoso da IA (conf < 0,5) colado na borda: dente, sombra, reflexo
        r = 0.25 * ((cx[2] - cx[0]) + (cx[3] - cx[1]))
        return cv2.pointPolygonTest(borda_px, ((cx[0] + cx[2]) / 2, (cx[1] + cx[3]) / 2), True) >= 2.0 * r
    manter = [i for i, cx in enumerate(caixas) if _metal_em_volta(dentro_px, cx) >= 0.75
              and (confs[i] == 0 or confs[i] >= 0.5 or longe_da_borda(cx))]
    caixas, confs, centros = caixas[manter], confs[manter], centros[manter]

    # regularização: simetria + diâmetros agrupados (o desenho fica homogêneo; a foto tem perspectiva e ruído)
    contorno_desenho = contorno_px
    diams_px = 0.5 * ((caixas[:, 2] - caixas[:, 0]) + (caixas[:, 3] - caixas[:, 1])) if len(caixas) else np.zeros(0)
    centros_desenho, reg = centros, None
    if regularizar:
        from .regularizar import regularizar as _reg
        dentro = np.zeros(img.shape[:2], np.uint8)
        cv2.drawContours(dentro, [contorno_px.astype(np.int32).reshape(-1, 1, 2)], -1, 255, -1)
        for c in abert_px:                               # as aberturas entram na simetria junto com a forma
            cv2.drawContours(dentro, [c.astype(np.int32).reshape(-1, 1, 2)], -1, 0, -1)
        reg = _reg(dentro, centros, diams_px)
        if reg is not None:
            contorno_desenho = _suavizar_fiel(reg["contorno"])
            centros_desenho, diams_px = reg["centros"], reg["diams"]
    abert_desenho = abert_px
    if reg is not None:
        abert_desenho = [_suavizar(c, frac=0.003) for c in reg.get("aberturas", [])]

    # pixels -> unidades do desenho (Y para cima)
    (_, _), (rw, rh), _ = cv2.minAreaRect(contorno_desenho.astype(np.float32))
    tamanho_px = max(rw, rh)                     # maior dimensão da peça na orientação dela (não na da foto)
    # escala: largura medida (paquímetro) > calibração da câmera (mm por pixel, câmera fixa) > sem escala (maior dim. = 100)
    if largura_mm:
        escala, fonte_escala = largura_mm / tamanho_px, "largura"
    elif mm_por_px:
        escala, fonte_escala = float(mm_por_px), "calibracao"
    else:
        escala, fonte_escala = 100.0 / tamanho_px, None
    P = np.c_[contorno_desenho[:, 0], -contorno_desenho[:, 1]] * escala
    ents, info = _entidades(P)
    for e in ents:   # contorno de foto vira polilinha: fecha (último ponto = primeiro) para o CAD achar o perfil
        if e.tipo == "polilinha" and len(ents) == 1 and math.dist(e.pontos[0], e.pontos[-1]) > 1e-6:
            e.pontos.append(e.pontos[0])

    aberturas = []
    for k, c in enumerate(abert_desenho, 1):
        Q = np.c_[c[:, 0], -c[:, 1]] * escala
        try:
            ents_a, _ = _entidades(Q)
        except Exception:
            ents_a = [Polilinha([tuple(p) for p in Q] + [tuple(Q[0])])]
        aberturas.append({"rotulo": f"A{k}", "contorno": ents_a, "contorno_mm": Q,
                          "area": round(float(cv2.contourArea(Q.astype(np.float32))), 1)})

    furos = []
    for dpx, c, (cx, cy) in zip(diams_px, confs, centros_desenho):
        diam = float(dpx) * escala
        furos.append({"centro": (cx * escala, -cy * escala), "raio_cad": round(diam / 2, 2), "diametro_cad": round(diam, 2),
                      "redondo": True, "confianca_ia": round(float(c), 3), "origem": "IA" if c > 0 else "geometria", "interpretacao": {"texto": "Furo"}})
    res = {"contorno": ents, "contorno_info": info, "contorno_pontos_mm": P, "furos": furos, "aberturas": aberturas,
           "escala": "mm aprox." if fonte_escala else "sem escala", "largura_informada_mm": largura_mm,
           "fonte_escala": fonte_escala, "mm_por_px": escala if fonte_escala else None}
    if fusao is not None:
        res["fusao"] = fusao
    try:
        dentes = _dentes(img, cheia)
    except Exception:
        dentes = None
    if dentes is not None:
        z, de_px = dentes
        eng = {"dentes": int(z)}
        if fonte_escala:
            de = de_px * escala
            m, padrao = _modulo(de, z)
            eng.update(diametro_externo=round(de, 1), modulo_calc=round(m, 2), modulo_padrao=padrao)
        res["engrenagem"] = eng
    if reg is not None:
        res["regularizacao"] = {k: reg[k] for k in ("simetria", "giro", "notas", "grupos", "perspectiva")}
    # regularizado: o referencial já está nos eixos de simetria, só translada; senão, alinha pela maior aresta reta
    res = alinhar(res, angulo=0.0 if reg is not None and reg["simetria"] != "sem simetria" else None)
    for k, f in enumerate(res["furos"], 1):
        f["rotulo"] = f"F{k}"
        f["interpretacao"] = {"texto": f"F{k}"}
    pts = res["contorno_pontos_mm"]
    res["dimensoes"] = {"largura": round(float(np.ptp(pts[:, 0])), 1), "altura": round(float(np.ptp(pts[:, 1])), 1)}
    res["_px"] = {"contorno": contorno_px, "caixas": caixas, "confs": confs, "tamanho_px": float(tamanho_px),
                  "aberturas": abert_px}
    return res


def conferencia(img, res):
    o = img.copy()
    esc = max(1.0, img.shape[1] / 2000)
    cv2.polylines(o, [res["_px"]["contorno"].astype(np.int32).reshape(-1, 1, 2)], True, (60, 230, 60), int(4 * esc), cv2.LINE_AA)
    for c in res["_px"].get("aberturas", []):
        cv2.polylines(o, [c.astype(np.int32).reshape(-1, 1, 2)], True, (255, 140, 0), int(3 * esc), cv2.LINE_AA)
    for (x0, y0, x1, y1), c in zip(res["_px"]["caixas"], res["_px"]["confs"]):
        cv2.rectangle(o, (int(x0), int(y0)), (int(x1), int(y1)), (0, 200, 255), int(3 * esc))
    na = len(res.get("aberturas", []))
    cv2.putText(o, f"ScanParts IA: {len(res['furos'])} furos" + (f", {na} aberturas" if na else ""), (int(30 * esc), int(60 * esc)), cv2.FONT_HERSHEY_SIMPLEX,
                1.6 * esc, (255, 255, 255), int(4 * esc), cv2.LINE_AA)
    return o


# ---------------------------------------------------------------------------------------------- folha (PDF)
def folha_pdf(res, caminho: Path, nome_peca="Peça", espessura=None, desenho_n="SP-IA-01"):
    """Folha A4 paisagem, 1º diedro: vista frontal em cima, vista superior embaixo, tabela de furos e legenda."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle, Rectangle

    un = "mm" if res["escala"] == "mm aprox." else "un."
    pts = amostrar_entidades(res["contorno"], 0.3)
    W, Hh = np.ptp(pts[:, 0]), np.ptp(pts[:, 1])
    fig = plt.figure(figsize=(11.69, 8.27))
    ax = fig.add_axes([0, 0, 1, 1]); ax.set_xlim(0, 297); ax.set_ylim(0, 210); ax.axis("off")
    ax.add_patch(Rectangle((20, 10), 267, 190, fill=False, lw=1.6))                     # margem (NBR 10068)

    # área das vistas e escala de desenho
    area_x, area_y, area_w, area_h = 28, 62, 170, 128
    alt_frontal = (espessura if espessura else 0)
    k = min(area_w / W, (area_h - 22) / (Hh + alt_frontal * 1.0 + 1e-6))
    ox = area_x + (area_w - W * k) / 2
    oy_sup = area_y                                                                   # vista superior (embaixo)
    oy_fr = oy_sup + Hh * k + 18                                                      # vista frontal (em cima)

    def T(x, y):
        return ox + x * k, oy_sup + y * k

    xy = np.array([T(x, y) for x, y in pts])
    ax.plot(xy[:, 0], xy[:, 1], color="black", lw=1.4)
    for a in res.get("aberturas", []):                 # aberturas internas (janelas, rasgos)
        pa = amostrar_entidades(a["contorno"], 0.3)
        xa = np.array([T(x, y) for x, y in np.vstack([pa, pa[:1]])])
        ax.plot(xa[:, 0], xa[:, 1], color="black", lw=1.2)
        cxa, cya = T(*np.asarray(a["contorno_mm"]).mean(axis=0))
        ax.text(cxa, cya, a["rotulo"], fontsize=6.5, color="#0d47a1", weight="bold", ha="center", va="center")
    for f in res["furos"]:
        cx, cy = T(*f["centro"]); r = f["raio_cad"] * k
        ax.add_patch(Circle((cx, cy), r, fill=False, lw=1.1))
        ax.plot([cx - r - 1.5, cx + r + 1.5], [cy, cy], color="0.35", lw=0.4, ls=(0, (6, 2, 1, 2)))
        ax.plot([cx, cx], [cy - r - 1.5, cy + r + 1.5], color="0.35", lw=0.4, ls=(0, (6, 2, 1, 2)))
        ax.text(cx + r + 0.6, cy + r + 0.4, f["rotulo"], fontsize=6.5, color="#1b5e20", weight="bold")
    # cotas gerais da vista superior (NBR 10126)
    x0, y0 = T(0, 0); x1, y1 = T(W, Hh)
    ax.annotate("", (x0, y0 - 6), (x1, y0 - 6), arrowprops=dict(arrowstyle="<->", lw=0.7))
    ax.text((x0 + x1) / 2, y0 - 5.2, f"{W:.1f}".replace(".", ","), ha="center", va="bottom", fontsize=7.5)
    ax.annotate("", (x0 - 6, y0), (x0 - 6, y1), arrowprops=dict(arrowstyle="<->", lw=0.7))
    ax.text(x0 - 6.8, (y0 + y1) / 2, f"{Hh:.1f}".replace(".", ","), ha="right", va="center", fontsize=7.5, rotation=90)
    ax.text((x0 + x1) / 2, y0 - 12, "VISTA SUPERIOR", ha="center", fontsize=8, weight="bold")

    if espessura:
        e = espessura * k
        ax.add_patch(Rectangle((x0, oy_fr), W * k, e, fill=False, lw=1.4))
        for f in res["furos"]:
            cx, _ = T(*f["centro"]); r = f["raio_cad"] * k
            for xx in (cx - r, cx + r):
                ax.plot([xx, xx], [oy_fr, oy_fr + e], color="black", lw=0.6, ls=(0, (3, 1.5)))
        ax.text(x1 + 3, oy_fr + e / 2, f"esp. {espessura:g}".replace(".", ","), va="center", fontsize=7)
        ax.text((x0 + x1) / 2, oy_fr + e + 2.5, "VISTA FRONTAL", ha="center", fontsize=8, weight="bold")

    # tabela de furos (coordenadas a partir do canto inferior esquerdo)
    tx, ty = 205, 190
    ax.text(tx, ty, "TABELA DE FUROS", fontsize=8, weight="bold")
    ax.text(tx, ty - 5, f"{'Furo':<6}{'X':>8}{'Y':>8}{'Ø':>8}", fontsize=6.5, family="monospace")
    linhas = res["furos"][:22]
    for i, f in enumerate(linhas):
        ax.text(tx, ty - 9 - i * 3.9, f"{f['rotulo']:<6}{f['centro'][0]:>8.1f}{f['centro'][1]:>8.1f}{f['diametro_cad']:>8.1f}".replace(".", ","),
                fontsize=6.5, family="monospace")
    if len(res["furos"]) > 22:
        ax.text(tx, ty - 9 - 22 * 3.9, f"... +{len(res['furos']) - 22} furos (ver relatorio.json)", fontsize=6)

    # notas
    na = len(res.get("aberturas", []))
    notas = ["NOTAS:", f"1. Desenho gerado por IA a partir de foto ({len(res['furos'])} furos"
                       + (f", {na} abertura(s) interna(s) A1..A{na}" if na else "") + ").",
             "2. Contorno: YOLO11n-seg treinado com fotos da peça (reserva: FastSAM); furos: YOLO11n (equipe).",
             (("3. Cotas aproximadas, escala pela largura informada." if res.get("fonte_escala") != "calibracao" else
              "3. Cotas aproximadas, escala pela calibração da câmera (altura fixa).") if un == "mm" else "3. SEM ESCALA: proporções da foto (maior dim. = 100 un.)."),
             "4. Conferir medidas críticas com paquímetro."]
    reg = res.get("regularizacao")
    if reg:
        partes = (["perspectiva corrigida pelos furos"] if reg.get("perspectiva") else []) + \
                 ([reg["simetria"]] if reg["simetria"] != "sem simetria" else []) + \
                 ([f"{len(reg['grupos'])} diâmetro(s) de furo"] if reg["grupos"] else [])
        if partes:
            notas.append("5. Regularizado: " + "; ".join(partes) + ".")
    eng = res.get("engrenagem")
    if eng:
        t = f"{len(notas)}. Engrenagem: {eng['dentes']} dentes (±1, contados pela foto)"
        if eng.get("diametro_externo"):
            t += f"; Ø ext. ≈ {eng['diametro_externo']} mm; módulo ≈ {eng['modulo_calc']}"
            t += f" (padrão provável m{eng['modulo_padrao']:g})" if eng.get("modulo_padrao") else ""
        notas.append(t + ".")
    import textwrap
    linhas_notas = []
    for i, t in enumerate(notas):            # quebra notas longas para não invadir o quadro de título
        partes = textwrap.wrap(t, 62) or [t]
        linhas_notas += [(partes[0], i == 0)] + [("    " + p, False) for p in partes[1:]]
    passo = min(4.0, 43.0 / max(1, len(linhas_notas) - 1))     # muitas notas: aperta para caber acima da margem
    for i, (t, negrito) in enumerate(linhas_notas):
        ax.text(24, 54 - i * passo, t, fontsize=6.5 if passo >= 3.6 else 6, weight="bold" if negrito else "normal")

    # legenda (carimbo)
    bx, by, bw, bh = 117, 10, 170, 32
    ax.add_patch(Rectangle((bx, by), bw, bh, fill=False, lw=1.2))
    for xx in (bx + 58, bx + 128):
        ax.plot([xx, xx], [by, by + bh], color="black", lw=0.8)
    ax.plot([bx, bx + bw], [by + 9, by + 9], color="black", lw=0.8)
    ax.text(bx + 29, by + 24, "FATEC SANTO ANDRÉ", ha="center", fontsize=8, weight="bold")
    ax.text(bx + 29, by + 18.5, "Tecnologia em Mecatrônica Industrial", ha="center", fontsize=5.6)
    ax.text(bx + 29, by + 14.5, "Projeto de Extensão – ScanParts", ha="center", fontsize=5.6)
    ax.text(bx + 61, by + 27.5, "Título:", fontsize=5.5)
    ax.text(bx + 93, by + 21, "SCANNER SCANPARTS", ha="center", fontsize=8, weight="bold")
    ax.text(bx + 93, by + 15, f"{nome_peca} – desenho gerado por IA", ha="center", fontsize=6)
    ax.text(bx + 131, by + 27.5, "Escala:", fontsize=5.5)
    ax.text(bx + 149, by + 20, "S/E" if un == "un." else "aprox.", ha="center", fontsize=9, weight="bold")
    ax.text(bx + 131, by + 12, "1º diedro", fontsize=6)
    ax.text(bx + 2, by + 3.3, "Material: —", fontsize=5.6)
    ax.text(bx + 61, by + 3.3, f"Data: {_dt.date.today():%d/%m/%Y}     Unidade: {un}", fontsize=5.6)
    ax.text(bx + 131, by + 5.5, "Desenho nº:", fontsize=5)
    ax.text(bx + 149, by + 1.5, desenho_n, ha="center", fontsize=8, weight="bold")

    fig.savefig(caminho)
    fig.savefig(Path(caminho).with_suffix(".png"), dpi=150)
    plt.close(fig)


# ---------------------------------------------------------------------------------------------- peça 3D (STL)
def exportar_stl(res, caminho: Path, espessura: float = 3.0):
    """Extruda o contorno (descontando os furos) e salva uma malha STL: abre direto no Visualizador 3D do Windows."""
    import trimesh
    from shapely.geometry import Point, Polygon

    ext = amostrar_entidades(res["contorno"], 0.5)
    chapa = Polygon(ext).buffer(0)
    for f in res["furos"]:
        chapa = chapa.difference(Point(*f["centro"]).buffer(f["raio_cad"], resolution=24))
    for a in res.get("aberturas", []):
        chapa = chapa.difference(Polygon(amostrar_entidades(a["contorno"], 0.5)).buffer(0))
    if chapa.geom_type != "Polygon":
        chapa = max(chapa.geoms, key=lambda g: g.area)
    malha = trimesh.creation.extrude_polygon(chapa, espessura)
    malha.export(str(caminho))
    return caminho
