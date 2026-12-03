"""Add-in do Fusion para a demo do ScanParts.

Fica vigiando o arquivo <capturas>/ultimo.json, que a demo grava quando alguém aperta 's'.
Quando ele muda, abre um design novo e roda o peca_fusion.py gerado (esboço + furos + extrusão).
A pasta de capturas vem do config.json que o instalar_fusion.py escreve ao lado deste arquivo.
"""
import adsk.core
import adsk.fusion
import importlib.util
import json
import os
import threading
import time
import traceback

EVENTO = "ScanPartsNovaPeca"
_app = None
_ui = None
_handlers = []
_parar = None
_evento = None


def _pasta_capturas():
    cfg = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    with open(cfg, encoding="utf-8") as f:
        return json.load(f)["capturas"]


class _AoChegarPeca(adsk.core.CustomEventHandler):
    def notify(self, args):
        try:
            info = json.loads(args.additionalInfo)
            script = info["script"]
            doc = _app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
            try:
                doc.name = "ScanParts " + info.get("nome", "peca")
            except Exception:
                pass
            spec = importlib.util.spec_from_file_location("peca_scanparts", script)
            modulo = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(modulo)
            modulo.run(None)
        except Exception:
            if _ui:
                _ui.messageBox("ScanParts: falha ao criar a peça\n" + traceback.format_exc())


class _Vigia(threading.Thread):
    def __init__(self, parar, arquivo):
        super().__init__(daemon=True)
        self.parar, self.arquivo = parar, arquivo
        self.ultimo = None
        if os.path.exists(arquivo):
            m = os.path.getmtime(arquivo)
            # peça gerada há pouco (ex.: a demo abriu o Fusion agora): processa; senão, só espera a próxima
            self.ultimo = None if time.time() - m < 300 else m

    def run(self):
        while not self.parar.wait(1.0):
            try:
                if not os.path.exists(self.arquivo):
                    continue
                m = os.path.getmtime(self.arquivo)
                if m != self.ultimo:
                    self.ultimo = m
                    with open(self.arquivo, encoding="utf-8") as f:
                        _app.fireCustomEvent(EVENTO, f.read())
            except Exception:
                pass


def run(context):
    global _app, _ui, _parar, _evento
    try:
        _app = adsk.core.Application.get()
        _ui = _app.userInterface
        _evento = _app.registerCustomEvent(EVENTO)
        h = _AoChegarPeca()
        _evento.add(h)
        _handlers.append(h)
        _parar = threading.Event()
        _Vigia(_parar, os.path.join(_pasta_capturas(), "ultimo.json")).start()
    except Exception:
        if _ui:
            _ui.messageBox("ScanParts: add-in não iniciou\n" + traceback.format_exc())


def stop(context):
    try:
        if _parar:
            _parar.set()
        for h in _handlers:
            _evento.remove(h)
        _handlers.clear()
        _app.unregisterCustomEvent(EVENTO)
    except Exception:
        pass
