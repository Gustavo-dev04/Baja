"""Regularização do desenho: a foto tem perspectiva, sombra e ruído, mas a peça real costuma ser simétrica e ter
poucos tamanhos de furo. Aqui:
  1. detecta a simetria da peça (espelho em 1 ou 2 eixos, giro de 180° ou 90°) olhando a forma E os furos;
  2. se achar, tira a média da forma e dos furos entre as partes iguais (o desenho fica simétrico e homogêneo);
  3. agrupa os diâmetros parecidos num valor só (ex.: 10× Ø9,9 e 6× Ø7,1).
Se a peça não for simétrica, só o passo 3 acontece. Tudo em pixels; quem chama converte para o desenho.
"""
import math

import cv2
import numpy as np

# operações de simetria no referencial alinhado (centro na origem, y para baixo)
OPS = {
    "espelho_v": np.array([[-1, 0], [0, 1]]),    # espelho no eixo vertical (esquerda <-> direita)
    "espelho_h": np.array([[1, 0], [0, -1]]),    # espelho no eixo horizontal (cima <-> baixo)
    "giro180": np.array([[-1, 0], [0, -1]]),
    "giro90": np.array([[0, -1], [1, 0]]),
}
IOU_MIN = 0.88        # forma: sobreposição mínima da máscara com a cópia espelhada/girada (peça com < 4 furos)
IOU_MIN_COM_FUROS = 0.78
FUROS_MIN = 0.8       # furos: fração mínima que tem par na posição espelhada/girada
AGRUPA_GRUPOS = 1.2  # tamanhos de furo diferentes: medianas a pelo menos 20% uma da outra


def _aplicar(A, op):
    """Aplica a operação a uma imagem quadrada com o centro da peça no meio."""
    if op == "espelho_v":
        return A[:, ::-1]
    if op == "espelho_h":
        return A[::-1, :]
    if op == "giro180":
        return A[::-1, ::-1]
    if op == "giro90":
        return np.rot90(A, -1)   # mesmo sentido da matriz OPS["giro90"] com y para baixo
    return A


def _iou(a, b):
    u = np.logical_or(a, b).sum()
    return np.logical_and(a, b).sum() / u if u else 0.0


def _matriz(centro, ang, S):
    M = cv2.getRotationMatrix2D((float(centro[0]), float(centro[1])), ang, 1.0)
    M[:, 2] += (S - 1) / 2 - np.asarray(centro, float)
    return M


def _canvas(cheia, centro, ang, S):
    """Máscara girada de `ang` graus em volta do centro, num quadrado S×S com o centro no meio."""
    M = _matriz(centro, ang, S)
    return cv2.warpAffine(cheia, M, (S, S), flags=cv2.INTER_NEAREST) > 0, M


def _grupo(geradores):
    """Fecha o conjunto de matrizes (grupo de simetria) a partir dos geradores."""
    els = [np.eye(2, dtype=int)]
    novos = [OPS[g] for g in geradores]
    while novos:
        m = novos.pop()
        if any((m == e).all() for e in els):
            continue
        els.append(m)
        novos += [m @ e for e in els] + [e @ m for e in els]
    return els


def _nome_grupo(n, geradores):
    if n == 8:
        return "simetria em 4 eixos (giro de 90°)"
    if n == 4 and "giro90" in geradores:
        return "simetria de giro de 90°"
    if n == 4:
        return "simetria em 2 eixos"
    if "giro180" in geradores:
        return "simetria de giro de 180°"
    return "simetria em 1 eixo"


# ---------------------------------------------------------------- giro de ordem N (estrela 5, cubo de 4 braços...)
IOU_GIRO = 0.80       # máscara girada 360°/N sobre ela mesma
CONTRASTE_GIRO = 0.08 # ... e bem acima do típico dos outros N (um disco liso bate em todos: não é sinal)


def _rot(ang):
    c, s = math.cos(ang), math.sin(ang)
    return np.array([[c, -s], [s, c]])


def _ordem_giro(A, P, tol):
    """Maior N (3..12) com a forma (e os furos fora do centro) iguais girando 360°/N em volta do centro do quadro."""
    S = A.shape[0]
    f = min(1.0, 240.0 / S)
    a = cv2.resize(A.astype(np.uint8), None, fx=f, fy=f, interpolation=cv2.INTER_NEAREST)
    cc = ((a.shape[1] - 1) / 2, (a.shape[0] - 1) / 2)
    ious = {}
    for N in range(2, 13):
        M = cv2.getRotationMatrix2D(cc, 360.0 / N, 1.0)
        ious[N] = _iou(a > 0, cv2.warpAffine(a, M, a.shape[::-1], flags=cv2.INTER_NEAREST) > 0)
    fora = P[np.linalg.norm(P, axis=1) > tol] if len(P) else P
    for N in range(12, 2, -1):
        # tem que ser um PICO: bem acima de N-1 e N+1 (quase-disco sobe aos poucos com N e não é simetria)
        vizinhos = [ious[k] for k in (N - 1, N + 1) if k in ious]
        if ious[N] < IOU_GIRO or ious[N] < max(vizinhos) + CONTRASTE_GIRO:
            continue
        if len(fora):
            alvo = fora @ _rot(2 * math.pi / N).T
            d = np.linalg.norm(alvo[:, None] - fora[None], axis=2).min(axis=1)
            if (d <= tol).mean() < FUROS_MIN:
                continue
        return N, ious[N]
    return 0, 0.0


def _media_geral(A, mats):
    """Forma média (mediana da distância à borda) entre as cópias A transformada por cada matriz 2×2 (centro no meio)."""
    S = A.shape[0]
    c = (S - 1) / 2
    d = _sdf(A)
    copias = []
    for g in mats:
        M = np.c_[g, c - g @ np.array([c, c])]
        copias.append(cv2.warpAffine(d, M, (S, S), flags=cv2.INTER_LINEAR, borderValue=float(d.min())))
    return np.median(np.stack(copias), axis=0) > 0


def _ponta_para_cima(A, P):
    """Peça de pontas (estrela, braços): gira o desenho para uma ponta ficar em cima. Quase-disco: deixa como está."""
    S = A.shape[0]
    c = (S - 1) / 2
    cs, _ = cv2.findContours(A.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cs:
        return A, P
    q = max(cs, key=cv2.contourArea).reshape(-1, 2).astype(float) - c
    r = np.hypot(q[:, 0], q[:, 1])
    if (r.max() - r.min()) < 0.2 * r.max():
        return A, P
    phi = math.atan2(q[r.argmax(), 1], q[r.argmax(), 0])     # ângulo da ponta (y para baixo)
    g = _rot(-math.pi / 2 - phi)                              # leva a ponta para -90° (em cima)
    M = np.c_[g, c - g @ np.array([c, c])]
    A2 = cv2.warpAffine(A.astype(np.uint8), M, (S, S), flags=cv2.INTER_NEAREST) > 0
    return A2, (P @ g.T if len(P) else P)


def _media_furos(P, diams, mats, tol):
    novosP, novosD = P.copy(), diams.copy()
    for i, p in enumerate(P):
        est, ds = [], []
        for g in mats:
            d = np.linalg.norm(P - g @ p, axis=1)
            j = int(d.argmin())
            if d[j] <= tol:
                est.append(np.linalg.inv(g) @ P[j]); ds.append(diams[j])
        if est:
            novosP[i], novosD[i] = np.mean(est, axis=0), np.mean(ds)
    return novosP, novosD


def _particao(v, k):
    """Melhor divisão de v (ordenado) em k grupos contíguos: menor soma das variâncias. n pequeno, força bruta."""
    import itertools
    n = len(v)
    melhor = None
    for cortes in itertools.combinations(range(1, n), k - 1):
        g = np.split(np.arange(n), cortes)
        custo = sum(((v[i] - v[i].mean()) ** 2).sum() for i in g)
        if melhor is None or custo < melhor[0]:
            melhor = (custo, g)
    return melhor


def agrupar_diametros(d):
    """Junta diâmetros parecidos num valor só. Aceita 2 ou 3 tamanhos se os grupos estiverem bem separados
    (medianas a pelo menos AGRUPA de distância e a divisão explicando a maior parte da variação)."""
    d = np.asarray(d, float)
    if len(d) == 0:
        return d, []
    ordem = np.argsort(d)
    v = d[ordem]
    total = ((v - v.mean()) ** 2).sum() + 1e-9
    escolha = [np.arange(len(v))]
    for k in (2, 3):
        if len(v) < k:
            break
        custo, g = _particao(v, k)
        meds = [np.median(v[i]) for i in g]
        if all(b >= AGRUPA_GRUPOS * a for a, b in zip(meds[:-1], meds[1:])) and 1 - custo / total >= 0.75:
            escolha = g
        else:
            break
    if len(escolha) == 1 and v[-1] > AGRUPA_GRUPOS * v[0]:
        return d, []          # tamanhos espalhados sem grupos claros (foto muito inclinada): não força nada
    out = d.copy()
    for i in escolha:
        out[ordem[i]] = np.median(v[i])
    return out, [(len(i), float(np.median(v[i]))) for i in sorted(escolha, key=lambda i: -len(i))]


def regularizar(cheia, centros, diams):
    """cheia: máscara da peça (uint8); centros: (N,2) px; diams: (N,) px.
    Devolve dict com contorno (px, referencial alinhado), centros, diams, giro (graus) e descrição."""
    centros = np.asarray(centros, float).reshape(-1, 2)
    diams = np.asarray(diams, float).reshape(-1)
    m = cv2.moments(cheia, binaryImage=True)
    if m["m00"] == 0:
        return None
    # centro: o dos furos (mais confiável que a máscara, que sofre com sombra e perspectiva); sem furos, o da máscara
    c_masc = np.array([m["m10"] / m["m00"], m["m01"] / m["m00"]])
    c = centros.mean(axis=0) if len(centros) >= 4 else c_masc
    if np.linalg.norm(c - c_masc) > 0.15 * math.sqrt(m["m00"]):
        c = c_masc                       # furos muito fora do centro da peça: não é padrão simétrico
    ys, xs = np.nonzero(cheia)
    R = float(np.hypot(xs - c[0], ys - c[1]).max()) * 1.05
    S = int(2 * R) | 1
    tol = max(0.6 * np.median(diams), 0.03 * R) if len(diams) else 0.03 * R

    def nos_eixos(M):
        return (centros @ M[:, :2].T + M[:, 2]) - (S - 1) / 2       # furos no referencial alinhado, centro na origem

    def casamento(P, op, suave=False):
        """Para cada furo, distância até o furo mais perto da posição transformada."""
        if not len(P):
            return np.zeros(0)
        alvo = P @ OPS[op].T
        d = np.linalg.norm(alvo[:, None, :] - P[None, :, :], axis=2).min(axis=1)
        return np.exp(-(d / tol) ** 2) if suave else d

    # 1) ângulo dos eixos de simetria: a forma (numa versão pequena) e os furos têm que bater com o espelho
    f = min(1.0, 240.0 / S)
    peq = cv2.resize(cheia, None, fx=f, fy=f, interpolation=cv2.INTER_NEAREST)
    Sp = int(S * f) | 1

    def nota(ang):
        A, _ = _canvas(peq, c * f, ang, Sp)
        P = nos_eixos(_matriz(c, ang, S))
        n = 0.0
        for op, B in (("espelho_v", A[:, ::-1]), ("espelho_h", A[::-1, :])):
            h = casamento(P, op, suave=True).mean() if len(P) >= 4 else 0.0
            n = max(n, _iou(A, B) + h)
        return n
    angs = np.arange(-45, 45, 1.0)
    melhor = max(angs, key=nota)
    melhor = max(np.arange(melhor - 1, melhor + 1.01, 0.25), key=nota)

    A, M = _canvas(cheia, c, melhor, S)
    P = nos_eixos(M)
    A, P, perspectiva = _retificar(A, P, S, tol, casamento)

    def par(pontos, op):
        d = casamento(pontos, op)
        return np.where(d <= tol, 0, -1)

    notas = {}
    for op in OPS:
        iou = _iou(A, _aplicar(A, op))
        frac = (par(P, op) >= 0).mean() if len(P) else 1.0
        notas[op] = (round(float(iou), 3), round(float(frac), 2))
    # com 4+ furos batendo na posição transformada a evidência é forte e a forma (perspectiva, sombra) pode errar mais
    def aceita(iou, frac):
        if len(P) >= 6 and frac >= 0.9:          # muitos furos batendo: a simetria é da peça; a forma ruim é a foto
            return iou >= 0.5
        return iou >= (IOU_MIN_COM_FUROS if len(P) >= 4 else IOU_MIN) and frac >= FUROS_MIN
    geradores = [op for op, (iou, frac) in notas.items() if aceita(iou, frac)]
    G = _grupo(geradores) if geradores else [np.eye(2, dtype=int)]

    # 1b) giro de ordem N (3..12): estrela, peças de N braços. Só quando espelho/90° não deram a simetria toda
    n_giro, iou_giro = (0, 0.0) if len(G) > 2 else _ordem_giro(A, P, tol)
    # 2) média entre as partes iguais
    if n_giro >= 3:
        Rk = [_rot(2 * math.pi * k / n_giro) for k in range(n_giro)]
        espelho = [OPS[g].astype(float) for g in geradores if g.startswith("espelho")][:1]
        mats = Rk + [r @ espelho[0] for r in Rk] if espelho else Rk
        A = _media_geral(A, mats)
        P, diams = _media_furos(P, diams, mats, tol)
        notas["giro"] = (round(float(iou_giro), 3), n_giro)
        A, P = _ponta_para_cima(A, P)
        descricao = (f"simetria de giro {n_giro}× ({360 / n_giro:.0f}°) e {n_giro} eixos" if espelho
                     else f"simetria de giro {n_giro}× ({360 / n_giro:.0f}°)")
    elif len(G) > 1:
        A = _media_forma(A, G, S, geradores, notas)
        novosP, novosD = P.copy(), diams.copy()
        for i, p in enumerate(P):
            est, ds = [], []
            for g in G:
                alvo = g @ p
                d = np.linalg.norm(P - alvo, axis=1)
                j = int(d.argmin())
                if d[j] <= tol:
                    est.append(np.linalg.inv(g) @ P[j])
                    ds.append(diams[j])
            if est:
                novosP[i], novosD[i] = np.mean(est, axis=0), np.mean(ds)
        P, diams = novosP, novosD
        descricao = _nome_grupo(len(G), geradores)
    else:
        descricao = "sem simetria"

    # 3) diâmetros agrupados
    diams, grupos = agrupar_diametros(diams)

    u = A.astype(np.uint8) * 255
    cs, hier = cv2.findContours(u, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    if not cs:
        return None
    externos = [i for i in range(len(cs)) if hier[0][i][3] < 0]
    i_ext = max(externos, key=lambda i: cv2.contourArea(cs[i]))
    contorno = cs[i_ext].reshape(-1, 2).astype(float)
    a_ext = cv2.contourArea(cs[i_ext])
    # aberturas internas (buracos na máscara que vieram carimbados de fora): filhos do contorno externo
    aberturas = [cs[i].reshape(-1, 2).astype(float) for i in range(len(cs))
                 if hier[0][i][3] == i_ext and cv2.contourArea(cs[i]) >= 0.001 * a_ext]
    return {"contorno": contorno, "centros": P + (S - 1) / 2, "diams": diams, "giro": float(melhor),
            "simetria": descricao, "notas": notas, "grupos": grupos, "cheia": u, "perspectiva": perspectiva,
            "aberturas": aberturas}


def _sdf(B):
    """Distância com sinal até a borda (+ dentro, - fora)."""
    u = B.astype(np.uint8)
    return cv2.distanceTransform(u, cv2.DIST_L2, 5) - cv2.distanceTransform(1 - u, cv2.DIST_L2, 5)


def _media_forma(A, G, S, geradores, notas):
    """Forma média entre as cópias simétricas: MEDIANA da distância à borda (contorno liso; um defeito numa cópia
    só, ou bem em cima de um eixo, some). Se a FORMA também tem giro de 90° (ex.: quadrado com 4 arcos iguais) tão
    bom quanto os espelhos aceitos, usa as 8 cópias na forma (os furos continuam com a simetria deles)."""
    Gf = G
    ious = [notas[g][0] for g in geradores if g in notas]
    if "giro90" not in geradores and len(G) == 4 and ious and notas["giro90"][0] >= 0.97 * min(ious):
        Gf = _grupo(list(geradores) + ["giro90"])
    c = (S - 1) / 2
    copias, ious = [], []
    for g in Gf:
        M = np.c_[g.astype(float), c * (1 - g.sum(axis=1))]
        B = cv2.warpAffine(A.astype(np.uint8), M, (S, S), flags=cv2.INTER_NEAREST) > 0
        copias.append(_sdf(B)); ious.append(_iou(A, B))
    media = np.median(np.stack(copias), axis=0) > 0
    # detalhe fino de verdade (dentes de engrenagem): num espelho, dente cai em vão e a mediana apaga os dentes.
    # Se o perímetro cair muito, usa só as cópias que batem quase exato (ex.: giro de 90° com 60 dentes).
    if _perimetro(media) < 0.9 * _perimetro(A):
        boas = [k for k, i in enumerate(ious) if i >= 0.985]
        if len(boas) < 2:
            return A
        media = np.median(np.stack([copias[k] for k in boas]), axis=0) > 0
    return media


def _perimetro(B):
    cs, _ = cv2.findContours(B.astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
    return sum(cv2.arcLength(c, True) for c in cs)


def _retificar(A, P, S, tol, casamento, folga=2.5, frac_min=0.8):
    """Corrige a perspectiva (celular inclinado) pelos furos: se o padrão de furos é QUASE simétrico (tolerância folgada),
    ajusta a homografia que o deixa simétrico e aplica a mesma correção na forma. Precisa de 6+ furos.
    Devolve (A, P, corrigiu?)."""
    if len(P) < 6:
        return A, P, False
    tol_f = folga * tol
    ops = [op for op in ("espelho_v", "espelho_h", "giro180") if (casamento(P, op) <= tol_f).mean() >= frac_min]
    if not ops:
        return A, P, False
    G = _grupo(ops)
    P0, Q = P.astype(np.float64), P.astype(np.float64)
    H = np.eye(3)
    for _ in range(6):
        T, ok = np.zeros_like(Q), np.zeros(len(Q), bool)
        for i, p in enumerate(Q):
            est = []
            for g in G:
                d = np.linalg.norm(Q - g @ p, axis=1)
                j = int(d.argmin())
                if d[j] <= tol_f:
                    est.append(np.linalg.inv(g) @ Q[j])
            if len(est) == len(G):
                T[i], ok[i] = np.mean(est, axis=0), True
        if ok.sum() < 6:
            return A, P, False
        H, _ = cv2.findHomography(P0[ok], T[ok], 0)
        if H is None:
            return A, P, False
        Q = cv2.perspectiveTransform(P0.reshape(-1, 1, 2), H).reshape(-1, 2)
    # segurança: correção pequena (celular um pouco inclinado), não uma deformação absurda
    J = H[:2, :2] / H[2, 2]
    sv = np.linalg.svd(J, compute_uv=False)
    if sv.max() / sv.min() > 1.35 or np.abs(H[2, :2] / H[2, 2]).max() * S > 0.5:
        return A, P, False
    c = (S - 1) / 2
    Tr = np.array([[1, 0, c], [0, 1, c], [0, 0, 1.0]])
    Hc = Tr @ H @ np.linalg.inv(Tr)
    A2 = cv2.warpPerspective(A.astype(np.uint8) * 255, Hc, (S, S), flags=cv2.INTER_LINEAR) > 127
    if not 0.75 <= A2.sum() / max(1, A.sum()) <= 1.33:
        return A, P, False
    return A2, Q, True
