"""Instala o add-in do ScanParts no Fusion (Windows/Mac). Rode uma vez:  python instalar_fusion.py

Depois abra (ou reinicie) o Fusion. Em Utilitários > Scripts e suplementos > Suplementos, o "ScanParts"
deve aparecer rodando. A partir daí, cada 's' na demo cria a peça sozinha num design novo.
"""
import json
import os
import platform
import shutil
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
ORIGEM = RAIZ / "fusion_addin" / "ScanParts"

if platform.system() == "Windows":
    base = Path(os.environ["APPDATA"]) / "Autodesk" / "Autodesk Fusion 360" / "API" / "AddIns"
else:
    base = Path.home() / "Library" / "Application Support" / "Autodesk" / "Autodesk Fusion 360" / "API" / "AddIns"
destino = base / "ScanParts"
base.mkdir(parents=True, exist_ok=True)
if destino.exists():
    shutil.rmtree(destino)
shutil.copytree(ORIGEM, destino)
capturas = RAIZ / "capturas"
capturas.mkdir(exist_ok=True)
(destino / "config.json").write_text(json.dumps({"capturas": str(capturas)}, ensure_ascii=False), encoding="utf-8")
print(f"Add-in instalado em: {destino}")
print(f"Pasta vigiada: {capturas}")
print("Abra ou reinicie o Fusion. Confira em Utilitários > Scripts e suplementos > aba Suplementos: 'ScanParts' rodando.")
