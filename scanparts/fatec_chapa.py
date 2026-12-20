"""Exporta a peça escaneada no formato de troca `fatec-chapa` v1.0 (projeto C.A.FATEC.R.B: JSON -> G-code -> plasma).

Regras do contrato (INTEGRACAO_SCANPARTS.md, seção 4):
  * mm, origem no canto inferior esquerdo da chapa, Y para cima;
  * contorno fechado SEM repetir o 1º ponto; sentido livre;
  * curvas viram polilinha com erro de corda <= 0,1 mm e segmentos de até ~1 mm;
  * sem auto-interseção nem pontos repetidos seguidos; furos inteiros dentro do externo;
  * >= 10 mm de folga até a borda da chapa; medida da peça final (sem kerf).
Uso:  exportar_fatec_chapa(pasta / "peca_fatec.json", res, espessura=3.0, nome="FLANGE-A")
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from .geometria import angulos_arco

ERRO_CORDA = 0.1      # mm
SEG_MAX = 1.0         # mm
FOLGA = 10.0          # mm até a borda da chapa


def _passo_ang(raio: float) -> float:
    """Ângulo por segmento que respeita o erro de corda e o comprimento máximo."""
    r = max(raio, 1e-6)
    pela_corda = 2 * math.acos(max(-1.0, 1 - ERRO_CORDA / r)) if r > ERRO_CORDA else math.pi / 2
    return max(min(pela_corda, SEG_MAX / r), 1e-3)


def _arco_pts(cx, cy, r, a0, a1):
    n = max(2, int(math.ceil(abs(a1 - a0) / _passo_ang(r))))
    t = np.linspace(a0, a1, n + 1)
    return np.c_[cx + r * np.cos(t), cy + r * np.sin(t)]


def _circulo(cx, cy, r):
    return _arco_pts(cx, cy, r, 0.0, 2 * math.pi)[:-1]          # fechamento implícito


def _contorno_externo(ents) -> np.ndarray:
    """Entidades (linhas/arcos/polilinhas em mm, Y para cima, em sequência) -> polilinha fechada."""
    partes = []
    for e in ents:
        if e.tipo == "linha":
            partes.append(np.array([e.p0, e.p1], float))
        elif e.tipo == "arco":
            a0, a1 = angulos_arco(e)
            partes.append(_arco_pts(e.centro[0], e.centro[1], e.raio, a0, a1))
        elif e.tipo == "polilinha":
            partes.append(np.asarray(e.pontos, float))
        elif e.tipo == "circulo":
            partes.append(_circulo(e.centro[0], e.centro[1], e.raio))
    if not partes:
        raise ValueError("peça sem contorno")
    return _limpar(np.vstack(partes))


def _limpar(P: np.ndarray, tol: float = 1e-3) -> np.ndarray:
    """Tira pontos repetidos seguidos e o fechamento repetido no fim."""
    out = [P[0]]
    for p in P[1:]:
        if np.hypot(*(p - out[-1])) > tol:
            out.append(p)
    if len(out) > 1 and np.hypot(*(out[-1] - out[0])) <= tol:
        out.pop()
    return np.array(out)


def _validar(externo, furos, avisos):
    """Confere com shapely (se tiver): externo simples, furos dentro e sem se tocar. Furo inválido sai, com aviso."""
    try:
        from shapely.geometry import Polygon
    except ImportError:
        avisos.append("Geometria não validada (shapely ausente): conferir no SVG do C.A.FATEC.R.B.")
        return furos
    ext = Polygon(externo)
    if not ext.is_valid:
        avisos.append("ATENÇÃO: contorno externo com auto-interseção; conferir antes de cortar.")
        return furos
    ok, polys = [], []
    for i, f in enumerate(furos, 1):
        pf = Polygon(f)
        if not ext.buffer(-0.5).contains(pf):
            avisos.append(f"Furo F{i} encosta/sai do contorno externo: removido.")
            continue
        if any(pf.intersects(q) for q in polys):
            avisos.append(f"Furo F{i} sobrepõe outro furo: removido.")
            continue
        ok.append(f); polys.append(pf)
    return ok


def montar_fatec_chapa(res: dict, espessura: float | None = None, nome: str = "PECA-1", job: str | None = None,
                       chapa: str = "1", material: str | None = None, largura_chapa: float = 2000.0,
                       altura_chapa: float = 1200.0) -> dict:
    """res: saída de desenho.analisar(). Devolve o dict fatec-chapa v1.0 (uma chapa, uma peça)."""
    avisos = []
    externo = _contorno_externo(res["contorno"])
    furos = [_circulo(f["centro"][0], f["centro"][1], f["diametro_cad"] / 2) for f in res["furos"]]
    furos += [_contorno_externo(a["contorno"]) for a in res.get("aberturas", [])]   # janelas/rasgos internos

    if res.get("escala") == "sem escala":
        avisos.append("SEM ESCALA: medidas em unidades da foto (maior dimensão = 100), NÃO em mm. "
                      "Refazer o scan com --largura-mm antes de cortar.")
    else:
        fonte = "calibração da câmera" if res.get("fonte_escala") == "calibracao" else "largura informada (paquímetro)"
        avisos.append(f"Escala pela {fonte}; conferir medidas críticas com paquímetro.")
    reg = res.get("regularizacao")
    if reg:
        avisos.append(f"Contorno regularizado pela IA ({reg.get('simetria')}; furos agrupados em diâmetros iguais).")
    n_geo = sum(1 for f in res["furos"] if f.get("origem") == "geometria")
    if n_geo:
        avisos.append(f"{n_geo} furo(s) achados só pela geometria (sem confirmação da IA): conferir.")
    if any(e.tipo == "polilinha" for e in res["contorno"]):
        avisos.append("Parte do contorno ficou como polilinha da foto (não virou reta/arco): conferir a borda.")
    if not espessura:
        avisos.append("Espessura não informada.")

    furos = _validar(externo, furos, avisos)

    # posiciona na chapa: canto inferior esquerdo da peça em (FOLGA, FOLGA)
    mn = externo.min(0)
    d = np.array([FOLGA, FOLGA]) - mn
    externo = externo + d
    furos = [f + d for f in furos]
    mx = externo.max(0)
    if mx[0] > largura_chapa - FOLGA or mx[1] > altura_chapa - FOLGA:
        avisos.append(f"Peça ({mx[0] - FOLGA:.0f} x {mx[1] - FOLGA:.0f}) não cabe na chapa {largura_chapa:.0f} x "
                      f"{altura_chapa:.0f} com {FOLGA:.0f} mm de folga.")

    def lista(P):
        return [[round(float(x), 3), round(float(y), 3)] for x, y in P]

    dados = {"formato": "fatec-chapa", "versao": "1.0", "origem": "scanparts", "unidade": "mm",
             "chapa": str(chapa), "largura": float(largura_chapa), "altura": float(altura_chapa),
             "avisos": avisos,
             "pecas": [{"nome": nome, "externo": lista(externo), "furos": [lista(f) for f in furos]}]}
    if job:
        dados["job"] = job
    if material:
        dados["material"] = material
    if espessura:
        dados["espessura"] = float(espessura)
    return dados


def exportar_fatec_chapa(caminho: Path, res: dict, **kw) -> dict:
    dados = montar_fatec_chapa(res, **kw)
    Path(caminho).write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    return dados
