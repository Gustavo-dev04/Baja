"""ScanParts – linha de comando.

  python3 -m scanparts tabuleiro --saida tabuleiro.pdf
  python3 -m scanparts capturar --saida foto.jpg                      (no Jetson, câmera CSI)
  python3 -m scanparts calibrar --fotos "calib/*.jpg" --referencia prato.jpg --saida calibracao.json
  python3 -m scanparts medir foto.jpg --calibracao calibracao.json --espessura 3 --saida resultado/
  python3 -m scanparts desenhar foto.jpg --saida desenho/                (IA: foto -> desenho técnico, sem calibração)
  python3 -m scanparts girar --impulsos 1                              (mesa giratória, Arduino na USB)
  python3 -m scanparts simular --saida demo_sintetica/                (gera fotos de teste sem a bancada)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2


def cmd_tabuleiro(a):
    from .calibracao import gerar_pdf_tabuleiro
    gerar_pdf_tabuleiro(Path(a.saida))
    print(f"Tabuleiro salvo em {a.saida}. Imprima em 100% e confira a régua de 50 mm.")


def cmd_capturar(a):
    from .captura import capturar
    img = capturar(a.sensor, a.largura, a.altura, a.exposicao_us, a.ganho, wbmode=a.wbmode, corrigir=not a.sem_correcao_cor)
    cv2.imwrite(a.saida, img)
    print(f"Foto salva em {a.saida} ({img.shape[1]}x{img.shape[0]})")


def cmd_calibrar(a):
    from . import calibracao as cb
    fotos = cb.expandir(a.fotos)
    print(f"{len(fotos)} fotos do tabuleiro")
    cal = cb.calibrar(fotos, a.referencia, racional=a.racional)
    cb.salvar(cal, Path(a.saida))
    print(f"Calibração salva em {a.saida}")


def cmd_medir(a):
    from . import calibracao as cb
    from .exportar import exportar_dxf, exportar_fusion
    from .medicao import Medidor, alinhar
    t0 = time.time()
    img = cv2.imread(a.foto)
    if img is None:
        sys.exit(f"Não consegui abrir {a.foto}")
    med = Medidor(cb.carregar(a.calibracao))
    # contraluz: luz por baixo da peça -> peça escura sobre fundo claro; o medidor espera peça clara, então inverte
    img_med = cv2.bitwise_not(img) if a.contraluz else img
    res = med.medir(img_med, a.espessura, arredondar_furos=not a.sem_norma)
    out = Path(a.saida)
    out.mkdir(parents=True, exist_ok=True)
    conf_img = med.sobreposicao(img, res)
    if a.ia:                      # etapa "Localização": YOLO confere os furos medidos
        from . import ia
        try:
            r = ia.conferir_furos(a.ia, img, med, res)
        except ImportError:
            r = None
            print("AVISO: IA não rodou – instale com 'pip3 install ultralytics'. A medição continua sem a conferência.")
        except Exception as e:   # modelo ausente/corrompido não pode derrubar a medição
            r = None
            print(f"AVISO: IA não rodou ({e}). A medição continua sem a conferência.")
        if r is not None:
            ia.desenhar(conf_img, r)
            print(f"IA: {r['furos_confirmados']}/{r['furos_medidos']} furos confirmados pelo YOLO"
                  + (f", {len(r['ia_sem_medida'])} caixa(s) sem furo medido – confira a foto" if r["ia_sem_medida"] else ""))
    cv2.imwrite(str(out / "conferencia.jpg"), conf_img)
    if not a.sem_alinhar:
        res = alinhar(res)        # CAD: maior aresta na horizontal, canto inferior esquerdo na origem
    exportar_dxf(out / "peca.dxf", res["contorno"], res["furos"], a.espessura)
    exportar_fusion(out / "peca_fusion.py", res["contorno"], res["furos"], a.espessura)
    relatorio = {k: v for k, v in res.items() if k not in ("contorno", "contorno_pontos_mm")}
    relatorio["contorno"] = [e.__dict__ for e in res["contorno"]]
    (out / "relatorio.json").write_text(json.dumps(relatorio, indent=1, ensure_ascii=False, default=float), encoding="utf-8")
    d = res["dimensoes_mm"]
    print(f"Peça {d['largura']:.2f} x {d['altura']:.2f} mm, espessura {a.espessura} mm, contorno: {res['contorno_info']}")
    for k, f in enumerate(res["furos"], 1):
        alt = f["interpretacao"].get("alternativas")
        print(f"  furo {k}: Ø{f['diametro_medido']:.2f} mm em ({f['centro'][0]:.2f}; {f['centro'][1]:.2f}) -> "
              f"{f['interpretacao']['texto']}" + (f"  (ou: {', '.join(alt)})" if alt else ""))
    print(f"Arquivos em {out}/ (conferencia.jpg, peca.dxf, peca_fusion.py, relatorio.json) – {time.time() - t0:.1f} s")


def cmd_desenhar(a):
    """Foto -> desenho técnico pela IA (sem calibração): contorno + furos, DXF, Fusion e folha PDF."""
    from . import desenho, infer
    from .exportar import exportar_dxf, exportar_fusion
    infer.configurar(a.backend, a.device)
    t0 = time.time()
    img = cv2.imread(a.foto)
    if img is None:
        sys.exit(f"Não consegui abrir {a.foto}")
    res = desenho.analisar(img, a.modelo, a.sam, a.conf, a.largura_mm)
    out = Path(a.saida)
    out.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out / "conferencia.jpg"), desenho.conferencia(img, res))
    exportar_dxf(out / "peca.dxf", res["contorno"], res["furos"], a.espessura)
    exportar_fusion(out / "peca_fusion.py", res["contorno"], res["furos"], a.espessura)
    desenho.folha_pdf(res, out / "desenho_tecnico.pdf", a.nome, a.espessura)
    rel = {k: v for k, v in res.items() if k not in ("contorno", "contorno_pontos_mm", "_px")}
    rel["contorno"] = [e.__dict__ for e in res["contorno"]]
    (out / "relatorio.json").write_text(json.dumps(rel, indent=1, ensure_ascii=False, default=float), encoding="utf-8")
    d = res["dimensoes"]
    n_ia = sum(f.get("origem") == "IA" for f in res["furos"])
    print(f"Furos: {len(res['furos'])} ({n_ia} pela IA, {len(res['furos']) - n_ia} completados pela geometria) | peça {d['largura']} x {d['altura']} {'mm (aprox.)' if a.largura_mm else 'un. (sem escala)'} | contorno: {res['contorno_info'].get('tipo')}")
    print(f"Arquivos em {out}/ (desenho_tecnico.pdf/.png, peca.dxf, peca_fusion.py, conferencia.jpg, relatorio.json) – {time.time() - t0:.1f} s")


def cmd_girar(a):
    from .mesa import Mesa
    with Mesa(a.porta) as mesa:
        mesa.configurar(velocidade=a.velocidade, impulso_ms=a.impulso_ms, sentido=a.sentido)
        total = mesa.girar(a.impulsos)
        print(f"Mesa girou {a.impulsos} impulso(s) – total desde que o Arduino ligou: {total} ({mesa.porta})")


def cmd_sequencia(a):
    """Modo 3D (futuro): foto, gira, foto, gira... A mesa só responde depois de parar, então a foto sai sem tremor."""
    from .captura import capturar
    from .mesa import Mesa
    out = Path(a.saida)
    out.mkdir(parents=True, exist_ok=True)
    with Mesa(a.porta) as mesa:
        mesa.configurar(velocidade=a.velocidade, impulso_ms=a.impulso_ms)
        for i in range(a.fotos):
            img = capturar(exposicao_us=a.exposicao_us, ganho=a.ganho)
            cv2.imwrite(str(out / f"volta_{i:02d}.jpg"), img)
            print(f"foto {i + 1}/{a.fotos}")
            if i < a.fotos - 1:
                mesa.girar(a.impulsos)
    print(f"{a.fotos} fotos em {out}/. O ângulo real de cada uma sai dos alvos do prato (24 marcas a cada 15°).")


def cmd_simular(a):
    import math
    from . import calibracao as cb
    from . import simulador as sm
    out = Path(a.saida)
    (out / "calibracao").mkdir(parents=True, exist_ok=True)
    cam = sm.Camera.imx219()
    for i, (R, t) in enumerate(sm.poses_calibracao(a.fotos_calibracao)):
        cv2.imwrite(str(out / "calibracao" / f"tabuleiro_{i:02d}.jpg"), sm.renderizar_tabuleiro(cam, R, t, seed=i))
    R, t = sm.pose_tabuleiro_plano()
    cv2.imwrite(str(out / "referencia_prato.jpg"), sm.renderizar_tabuleiro(cam, R, t, seed=99))
    peca = sm.PECAS[a.peca]()
    img, _ = sm.renderizar_peca(cam, peca, a.espessura, math.radians(a.angulo), 0, 0, seed=1)
    cv2.imwrite(str(out / f"{a.peca}.jpg"), img)
    print(f"Fotos sintéticas em {out}/. Próximo passo:\n"
          f"  python3 -m scanparts calibrar --fotos \"{out}/calibracao/*.jpg\" --referencia {out}/referencia_prato.jpg --saida {out}/calibracao.json\n"
          f"  python3 -m scanparts medir {out}/{a.peca}.jpg --calibracao {out}/calibracao.json --espessura {a.espessura} --saida {out}/resultado")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="scanparts", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("tabuleiro", help="gera o PDF do tabuleiro de calibração")
    p.add_argument("--saida", default="tabuleiro_scanparts.pdf")
    p.set_defaults(f=cmd_tabuleiro)
    p = sub.add_parser("capturar", help="tira uma foto com a IMX219 (Jetson)")
    p.add_argument("--saida", default="foto.jpg")
    p.add_argument("--sensor", type=int, default=0)
    p.add_argument("--largura", type=int, default=3280)
    p.add_argument("--altura", type=int, default=2464)
    p.add_argument("--exposicao-us", type=int, default=None, help="exposição fixa em µs (sem automático)")
    p.add_argument("--ganho", type=float, default=None)
    p.add_argument("--wbmode", type=int, default=1, help="balanço de branco do ISP: 0 desligado, 1 automático, 2 incandescente, 3 fluorescente, 5 luz do dia")
    p.add_argument("--sem-correcao-cor", action="store_true", help="não aplica a correção de cor por software")
    p.set_defaults(f=cmd_capturar)
    p = sub.add_parser("calibrar", help="calibra a lente e o prato")
    p.add_argument("--fotos", required=True, help='padrão das fotos do tabuleiro, ex.: "calib/*.jpg"')
    p.add_argument("--referencia", required=True, help="foto do tabuleiro deitado no centro do prato")
    p.add_argument("--saida", default="calibracao.json")
    p.add_argument("--racional", action="store_true", help="modelo de distorção com 8 coeficientes (lentes muito abertas)")
    p.set_defaults(f=cmd_calibrar)
    p = sub.add_parser("medir", help="mede a peça e gera DXF + script do Fusion")
    p.add_argument("foto")
    p.add_argument("--calibracao", default="calibracao.json")
    p.add_argument("--espessura", type=float, required=True, help="espessura da chapa em mm (paquímetro)")
    p.add_argument("--saida", default="resultado")
    p.add_argument("--sem-norma", action="store_true", help="não arredonda os furos para a medida de norma")
    p.add_argument("--sem-alinhar", action="store_true", help="mantém a posição da peça no prato (não alinha ao eixo X)")
    p.add_argument("--ia", default=None, help="modelo YOLO (.pt/.engine) que confere os furos medidos, ex.: ia/modelos/furos_v1.pt")
    p.add_argument("--contraluz", action="store_true", help="luz por baixo da peça (silhueta escura em fundo claro)")
    p.set_defaults(f=cmd_medir)
    p = sub.add_parser("desenhar", help="foto -> desenho técnico pela IA (forma + furos, sem calibração)")
    p.add_argument("foto")
    p.add_argument("--saida", default="desenho")
    p.add_argument("--nome", default="Peça", help="nome da peça na legenda do desenho")
    p.add_argument("--largura-mm", type=float, default=None, help="maior dimensão real da peça (opcional): as cotas viram mm aproximados")
    p.add_argument("--espessura", type=float, default=3.0, help="espessura para a vista frontal e a extrusão no Fusion")
    p.add_argument("--modelo", default=str(Path(__file__).resolve().parent.parent / "ia" / "modelos" / "furos_v1.pt"))
    p.add_argument("--sam", default=str(Path(__file__).resolve().parent.parent / "ia" / "modelos" / "FastSAM-s.pt"))
    p.add_argument("--conf", type=float, default=0.35, help="confiança mínima da IA para aceitar um furo")
    p.add_argument("--backend", default="torch", choices=["torch", "openvino", "tensorrt"],
                   help="torch (padrão, Jetson/PC), openvino (notebook Intel), tensorrt (.engine no Jetson)")
    p.add_argument("--device", default="AUTO", choices=["GPU", "CPU", "AUTO"], help="dispositivo do OpenVINO")
    p.set_defaults(f=cmd_desenhar)
    p = sub.add_parser("girar", help="gira a mesa (Arduino + L298N pela USB)")
    p.add_argument("--impulsos", type=int, default=1)
    p.add_argument("--porta", default=None, help="ex.: /dev/ttyACM0 (padrão: acha sozinho)")
    p.add_argument("--velocidade", type=int, default=None, help="força do impulso, 0 a 255")
    p.add_argument("--impulso-ms", type=int, default=None, help="duração do impulso em ms")
    p.add_argument("--sentido", type=int, choices=[0, 1], default=None)
    p.set_defaults(f=cmd_girar)
    p = sub.add_parser("sequencia", help="tira N fotos girando a mesa entre elas (modo 3D)")
    p.add_argument("--fotos", type=int, default=24)
    p.add_argument("--saida", default="volta")
    p.add_argument("--impulsos", type=int, default=1, help="impulsos entre uma foto e outra")
    p.add_argument("--porta", default=None)
    p.add_argument("--velocidade", type=int, default=None)
    p.add_argument("--impulso-ms", type=int, default=None)
    p.add_argument("--exposicao-us", type=int, default=None)
    p.add_argument("--ganho", type=float, default=None)
    p.set_defaults(f=cmd_sequencia)
    p = sub.add_parser("simular", help="gera fotos sintéticas da bancada para testar sem hardware")
    p.add_argument("--saida", default="demo_sintetica")
    p.add_argument("--peca", default="suporte_retangular", choices=["suporte_retangular", "suporte_L", "flange"])
    p.add_argument("--espessura", type=float, default=3.0)
    p.add_argument("--angulo", type=float, default=20.0)
    p.add_argument("--fotos-calibracao", type=int, default=15)
    p.set_defaults(f=cmd_simular)
    a = ap.parse_args(argv)
    a.f(a)


if __name__ == "__main__":
    main()
