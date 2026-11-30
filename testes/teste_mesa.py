"""Teste da mesa giratória sem a placa.

Compila o firmware de verdade (firmware/mesa_l298n/mesa_l298n.ino) para o PC, com um Arduino
de mentira (testes/arduino_stub), liga ele numa porta serial virtual (pty) e conversa com ele
pelo mesmo scanparts.mesa.Mesa que roda no Jetson.

Uso: python3 testes/teste_mesa.py      (precisa de g++ e pyserial)
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
import tty
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from scanparts.mesa import ErroMesa, Mesa  # noqa: E402

STUB = RAIZ / "testes" / "arduino_stub"
INO = RAIZ / "firmware" / "mesa_l298n" / "mesa_l298n.ino"


def compilar(destino: Path):
    cmd = ["g++", "-std=c++17", "-O1", "-Wall", "-Wno-sign-compare", f"-I{STUB}", "-include", "Arduino.h",
           "-x", "c++", str(INO), "-x", "c++", str(STUB / "main.cpp"), "-o", str(destino)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit("Firmware não compilou:\n" + r.stderr)
    if r.stderr.strip():
        print("avisos do compilador:\n" + r.stderr)


def main():
    ok = 0
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "mesa"
        compilar(exe)
        print("firmware compilou")
        mestre, escravo = os.openpty()
        tty.setraw(escravo)
        log = open(Path(tmp) / "pinos.log", "w")
        # o Arduino de verdade reinicia quando a porta é aberta e só depois anuncia "pronta":
        # o atraso imita esse reinício (o pyserial limpa o que chegou antes de abrir)
        arduino = subprocess.Popen(["sh", "-c", f"sleep 0.4; exec '{exe}'"], stdin=mestre, stdout=mestre, stderr=log)
        porta = os.ttyname(escravo)
        try:
            with Mesa(porta, timeout_s=5, esperar_reset_s=0.5) as mesa:
                def checar(nome, cond):
                    nonlocal ok
                    print(("  ok   " if cond else "  FALHOU ") + nome)
                    if not cond:
                        raise SystemExit(1)
                    ok += 1

                checar(f"anunciou que está pronta ({mesa.banner!r})", mesa.banner.startswith("SCANPARTS MESA"))
                st = mesa.status()
                checar(f"parâmetros do código base {st}", (st["V"], st["T"], st["P"], st["AUTO"]) == (200, 100, 2000, 0))

                t0 = time.time()
                n = mesa.girar()
                dt = time.time() - t0
                checar(f"G: 1 impulso, respondeu OK {n} depois de a mesa parar ({dt:.2f} s)", n == 1 and dt >= 0.38)

                mesa.configurar(velocidade=180, impulso_ms=60, sentido=1)
                st = mesa.status()
                checar(f"configurou V/T/D {st}", (st["V"], st["T"], st["D"]) == (180, 60, 1))
                n = mesa.girar(3)
                checar(f"G 3: total {n}", n == 4)

                try:
                    mesa.configurar(velocidade=300)
                    checar("V 300 recusado", False)
                except ErroMesa as e:
                    checar(f"V 300 recusado ({e})", True)
                try:
                    mesa.comando("X")
                    checar("comando desconhecido recusado", False)
                except ErroMesa:
                    checar("comando desconhecido recusado", True)

                mesa.configurar(pausa_ms=200)
                mesa.automatico(True)
                time.sleep(1.0)
                mesa.automatico(False)
                n_auto = mesa.status()["N"]
                checar(f"modo automático girou sozinho ({n_auto - 4} impulsos em ~1 s)", 3 <= n_auto - 4 <= 6)
                time.sleep(0.5)
                checar("modo automático parou", mesa.status()["N"] == n_auto)
        finally:
            arduino.kill()
            log.close()
        pinos = (Path(tmp) / "pinos.log").read_text()
        pwm = [int(v) for v in re.findall(r"analogWrite 9 (\d+)", pinos)]
        checar_pwm = 180 in pwm and 200 in pwm and pwm[-1] == 0
        print(("  ok   " if checar_pwm else "  FALHOU ") + "PWM no pino 9 (ENA): impulsos com 200 e 180, motor termina parado")
        if not checar_pwm:
            raise SystemExit(1)
        ok += 1
        sentido = re.findall(r"digitalWrite (\d) (\d)", pinos)
        ok_d = sentido[:2] == [("8", "0"), ("7", "1")] and ("8", "1") in sentido
        print(("  ok   " if ok_d else "  FALHOU ") + "IN1/IN2: começa girando para a direita e inverte com D 1")
        if not ok_d:
            raise SystemExit(1)
        ok += 1
    print(f"{ok} verificações ok")


if __name__ == "__main__":
    main()
