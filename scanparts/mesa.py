"""Mesa giratória: conversa com o Arduino (firmware/mesa_l298n) pela serial USB.

    with Mesa() as mesa:          # acha /dev/ttyACM* ou /dev/ttyUSB* sozinho
        mesa.configurar(velocidade=200, impulso_ms=100)
        mesa.girar()              # um impulso; volta quando a mesa já parou
"""
from __future__ import annotations

import glob
import time


class ErroMesa(RuntimeError):
    pass


def encontrar_porta() -> str:
    """Linux/Jetson: /dev/ttyACM*, /dev/ttyUSB*. Windows: COMx (via pyserial list_ports)."""
    portas = sorted(glob.glob("/dev/ttyACM*")) + sorted(glob.glob("/dev/ttyUSB*"))
    if not portas:
        try:
            from serial.tools import list_ports
            portas = [p.device for p in list_ports.comports()
                      if any(k in f"{p.description} {p.manufacturer}".lower() for k in ("arduino", "ch340", "usb serial", "usb-serial"))]
            portas = portas or [p.device for p in list_ports.comports()]
        except ImportError:
            pass
    if not portas:
        raise ErroMesa("Nenhum Arduino encontrado (Linux: /dev/ttyACM*, /dev/ttyUSB*; Windows: COMx). Confira o cabo USB.")
    return portas[0]


class Mesa:
    def __init__(self, porta: str | None = None, baud: int = 115200, timeout_s: float = 10.0, esperar_reset_s: float = 2.0):
        import serial  # pyserial
        self.porta = porta or encontrar_porta()
        self.ser = serial.Serial(self.porta, baud, timeout=timeout_s)
        # abrir a serial reinicia o Arduino Uno/Nano: espera ele anunciar que está pronto
        self.ser.timeout = 0.5
        fim = time.time() + esperar_reset_s + 3.0
        self.banner = ""
        while time.time() < fim:
            ln = self._ler_linha(tolerar_vazio=True)
            if ln.startswith("SCANPARTS MESA"):
                self.banner = ln
                break
        self.ser.timeout = timeout_s
        self.ser.reset_input_buffer()

    # ------------------------------------------------------------ baixo nível
    def _ler_linha(self, tolerar_vazio=False) -> str:
        ln = self.ser.readline().decode("ascii", "replace").strip()
        if not ln and not tolerar_vazio:
            raise ErroMesa(f"A mesa não respondeu em {self.ser.timeout:.0f} s ({self.porta}).")
        return ln

    def comando(self, texto: str) -> str:
        self.ser.write((texto.strip() + "\n").encode("ascii"))
        resp = self._ler_linha()
        if resp.startswith("ERRO"):
            raise ErroMesa(f"{texto!r}: {resp}")
        return resp

    # ------------------------------------------------------------ alto nível
    def girar(self, impulsos: int = 1) -> int:
        """Gira e só volta quando a mesa parou. Devolve o total de impulsos desde que o Arduino ligou."""
        resp = self.comando(f"G {int(impulsos)}")
        if not resp.startswith("OK"):
            raise ErroMesa(f"Resposta inesperada: {resp!r}")
        partes = resp.split()
        return int(partes[1]) if len(partes) > 1 else -1

    def configurar(self, velocidade: int | None = None, impulso_ms: int | None = None,
                   pausa_ms: int | None = None, sentido: int | None = None):
        for letra, v in (("V", velocidade), ("T", impulso_ms), ("P", pausa_ms), ("D", sentido)):
            if v is not None:
                self.comando(f"{letra} {int(v)}")

    def automatico(self, ligar: bool = True):
        self.comando("A" if ligar else "S")

    def status(self) -> dict:
        resp = self.comando("?")
        if not resp.startswith("STATUS"):
            raise ErroMesa(f"Resposta inesperada: {resp!r}")
        return {k: int(v) for k, v in (p.split("=") for p in resp.split()[1:])}

    def fechar(self):
        self.ser.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.fechar()
