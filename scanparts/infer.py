"""Backend de inferência selecionável: torch (Jetson/PC) ou OpenVINO (notebook Intel).

    from scanparts import infer
    infer.configurar(backend="openvino", device="GPU")     # GPU | CPU | AUTO
    m = infer.yolo("ia/modelos/furos_v1.pt", imgsz=640)      # exporta para OpenVINO na 1ª vez, depois só carrega

Os pesos .pt não mudam: o OpenVINO usa uma cópia convertida (FP16) salva em ia/modelos/<nome>_<imgsz>_openvino_model/.
No Jetson: backend tensorrt (engine FP16 gerado sozinho na 1ª vez, ia/modelos/<nome>_<imgsz>.engine) ou torch.
"""
from __future__ import annotations

import shutil
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CACHE_DIR = RAIZ / "ov_cache"

_cfg = {"backend": "torch", "device": "AUTO"}
_cache_modelos = {}
_core_com_cache = False


def configurar(backend: str = "torch", device: str = "AUTO"):
    backend, device = backend.lower(), device.upper()
    if backend not in ("torch", "openvino", "tensorrt"):
        raise ValueError("backend deve ser torch, openvino ou tensorrt")
    if device not in ("GPU", "CPU", "AUTO"):
        raise ValueError("device deve ser GPU, CPU ou AUTO")
    _cfg.update(backend=backend, device=device)
    if backend == "openvino":
        _ativar_cache_openvino()


def config() -> dict:
    return dict(_cfg)


def get_device():
    """Dispositivo para o Ultralytics. torch: deixa o Ultralytics escolher (cuda no Jetson, cpu no PC)."""
    if _cfg["backend"] != "openvino":
        return None
    import ultralytics
    novo = tuple(int(x) for x in ultralytics.__version__.split(".")[:2]) >= (8, 4)
    if novo:   # 8.4+: nomes do PyTorch, 'xpu' = GPU Intel, None = AUTO
        return {"GPU": "xpu", "CPU": "cpu", "AUTO": None}[_cfg["device"]]
    return {"GPU": "intel:gpu", "CPU": "intel:cpu", "AUTO": "intel:auto"}[_cfg["device"]]


def _ativar_cache_openvino():
    """Liga o cache de compilação (CACHE_DIR) em todo ov.Core que o Ultralytics criar: a demo abre rápido da 2ª vez."""
    global _core_com_cache
    if _core_com_cache:
        return
    import openvino as ov
    CACHE_DIR.mkdir(exist_ok=True)
    base = ov.Core

    class _CoreComCache(base):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.set_property({"CACHE_DIR": str(CACHE_DIR)})

    ov.Core = _CoreComCache
    _core_com_cache = True


def _pasta_openvino(pt: Path, imgsz: int) -> Path:
    return pt.with_name(f"{pt.stem}_{imgsz}_openvino_model")


def exportar_openvino(pt: str | Path, imgsz: int, sam: bool = False) -> Path:
    """Converte .pt -> OpenVINO IR FP16 (sem retreinar). Fica salvo; só roda uma vez por modelo/tamanho."""
    pt = Path(pt)
    destino = _pasta_openvino(pt, imgsz)
    xmls = list(destino.glob("*.xml")) if destino.exists() else []
    if xmls and xmls[0].stat().st_mtime >= pt.stat().st_mtime:
        return destino                      # já convertido (e o .pt não mudou depois: senão converte de novo)
    from ultralytics import YOLO, FastSAM
    if sam:
        # FastSAM: entrada dinâmica (retangular, igual ao PyTorch) e FP32 – o contorno fica igual ao original.
        # Só roda quando se gera um desenho (tecla 's'), então a velocidade aqui pesa pouco.
        saida = Path(FastSAM(str(pt)).export(format="openvino", half=False, dynamic=True, imgsz=imgsz))
    else:
        saida = Path(YOLO(str(pt)).export(format="openvino", half=True, imgsz=imgsz))
    if destino.exists():
        shutil.rmtree(destino)
    saida.rename(destino)
    return destino


def exportar_tensorrt(pt: str | Path, imgsz: int, sam: bool = False) -> Path:
    """Jetson: .pt -> engine TensorRT (FP16; FP32 no TensorRT 11 sem modelopt) em ia/modelos/<nome>_<imgsz>.engine. Só na 1ª vez (minutos); depois carrega.
    O engine é ligado à versão do TensorRT/JetPack: se formatar o Jetson, ele é refeito sozinho."""
    pt = Path(pt)
    destino = pt.with_name(f"{pt.stem}_{imgsz}.engine")
    if destino.exists() and destino.stat().st_mtime >= pt.stat().st_mtime:
        return destino
    _sem_telemetria()
    from ultralytics import YOLO, FastSAM
    from ultralytics.utils import checks
    checks.AUTOINSTALL = False      # não deixa o Ultralytics trocar pacotes (numpy 2 quebra o OpenCV do JetPack)
    print(f"Convertendo {pt.name} para TensorRT (imgsz {imgsz}). Só na 1ª vez, leva alguns minutos...")
    # TensorRT 11 (JetPack 7) só faz FP16 com o nvidia-modelopt (que puxa numpy 2 e quebra o OpenCV do JetPack):
    # sem ele, engine FP32 (ainda na GPU, bem mais rápido que o PyTorch)
    import importlib.util
    import tensorrt as trt
    fp16 = int(trt.__version__.split(".")[0]) < 11 or importlib.util.find_spec("modelopt") is not None
    print(f"  TensorRT {trt.__version__}: engine {'FP16' if fp16 else 'FP32'}")
    m = FastSAM(str(pt)) if sam else YOLO(str(pt))
    saida = Path(m.export(format="engine", half=fp16, imgsz=imgsz, device=0, workspace=1, simplify=False,
                          verbose=False))   # simplify=False: só precisa do pacote onnx (sem onnxruntime/onnxslim)
    saida.replace(destino)
    return destino


def preparar_tensorrt():
    """Converte todos os modelos da demo (chamado pelo jetson/instalar_jetson.sh)."""
    modelos = RAIZ / "ia" / "modelos"
    feitos = [exportar_tensorrt(modelos / "furos_v1.pt", 640), exportar_tensorrt(modelos / "furos_v1.pt", 1280)]
    if (modelos / "forma_v1.pt").exists():
        feitos.append(exportar_tensorrt(modelos / "forma_v1.pt", 640))
    if (modelos / "FastSAM-s.pt").exists():
        feitos.append(exportar_tensorrt(modelos / "FastSAM-s.pt", 1024, sam=True))
    for f in feitos:
        print("ok:", f.name)


def _sem_telemetria():
    """Demo offline: não tenta mandar estatísticas de uso do Ultralytics pela rede."""
    try:
        from ultralytics import settings
        if settings.get("sync", False):
            settings.update({"sync": False})
    except Exception:
        pass


def _carregar(pt: str | Path, imgsz: int, sam: bool, task: str = "detect"):
    _sem_telemetria()
    from ultralytics import YOLO, FastSAM
    classe = FastSAM if sam else YOLO
    pt = Path(pt)
    chave = (str(pt), imgsz, _cfg["backend"], _cfg["device"])
    if chave in _cache_modelos:
        return _cache_modelos[chave]
    if _cfg["backend"] == "openvino":
        pasta = str(exportar_openvino(pt, imgsz, sam))
        modelo = classe(pasta) if sam else classe(pasta, task=task)
    elif _cfg["backend"] == "tensorrt":
        engine = exportar_tensorrt(pt, imgsz, sam)
        modelo = classe(str(engine)) if sam else classe(str(engine), task=task)
    else:
        modelo = classe(str(pt))
    _cache_modelos[chave] = modelo
    return modelo


def yolo(pt, imgsz=640):
    return _carregar(pt, imgsz, sam=False)


def yolo_seg(pt, imgsz=640):
    """YOLO de segmentação (modelo de FORMA da peça, ia/modelos/forma_v1.pt)."""
    return _carregar(pt, imgsz, sam=False, task="segment")


def fastsam(pt, imgsz=1024):
    return _carregar(pt, imgsz, sam=True)


def kwargs_predict(imgsz: int) -> dict:
    kw = {"imgsz": imgsz, "verbose": False}
    dev = get_device()
    if _cfg["backend"] == "openvino" and dev is not None:
        kw["device"] = dev
    elif _cfg["backend"] == "tensorrt":
        kw["device"] = 0                    # GPU do Jetson
    return kw


def aquecer(modelo, imgsz: int, n: int = 3):
    """Warmup: as primeiras inferências (compilação na GPU) não entram na medição nem atrasam a demo."""
    import numpy as np
    img = np.zeros((imgsz, imgsz, 3), np.uint8)
    for _ in range(n):
        modelo.predict(img, **kwargs_predict(imgsz))
