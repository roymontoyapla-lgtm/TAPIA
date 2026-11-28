# -*- coding: utf-8 -*-
"""
Crea el acceso directo de TAPIA en el escritorio.

    python scripts\\crear_acceso_directo.py

Existe ademas crear_acceso_directo.ps1, que hace lo mismo, pero PowerShell
bloquea por defecto los ficheros .ps1 ("la ejecucion de scripts esta
deshabilitada en este sistema"). Esa restriccion se aplica a los ficheros,
no a los comandos sueltos, asi que aqui el acceso directo se crea pasandole
a PowerShell un comando en linea. No hace falta cambiar ninguna politica
del sistema ni instalar nada.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

RAIZ = Path(__file__).resolve().parent.parent


def buscar_pythonw() -> Optional[Path]:
    """
    Ruta a pythonw.exe, que arranca sin ventana de consola.

    Se busca junto al interprete actual; si no estuviera, en el PATH.
    """
    candidato = Path(sys.executable).with_name("pythonw.exe")
    if candidato.exists():
        return candidato
    for nombre in ("pythonw", "pyw"):
        encontrado = shutil.which(nombre)
        if encontrado:
            return Path(encontrado)
    return None


def escritorio() -> Path:
    """Carpeta del escritorio del usuario."""
    perfil = os.getenv("USERPROFILE") or str(Path.home())
    for nombre in ("Desktop", "Escritorio"):
        ruta = Path(perfil) / nombre
        if ruta.is_dir():
            return ruta
    return Path(perfil) / "Desktop"


def _ps_cadena(valor: str) -> str:
    """Cita un texto para PowerShell, doblando las comillas simples."""
    return "'" + str(valor).replace("'", "''") + "'"


def comando_powershell(destino: Path, pythonw: Path, script: Path,
                       directorio: Path, icono: Optional[Path]) -> List[str]:
    """
    Comando que crea el .lnk. Se usa -Command (no -File) justamente para
    no chocar con la politica de ejecucion de PowerShell.
    """
    lineas = [
        "$s = New-Object -ComObject WScript.Shell",
        f"$a = $s.CreateShortcut({_ps_cadena(destino)})",
        f"$a.TargetPath = {_ps_cadena(pythonw)}",
        f"$a.Arguments = {_ps_cadena(chr(34) + str(script) + chr(34))}",
        f"$a.WorkingDirectory = {_ps_cadena(directorio)}",
        "$a.Description = 'TAPIA - Triaje Automatizado por IA'",
    ]
    if icono and icono.exists():
        lineas.append(f"$a.IconLocation = {_ps_cadena(icono)}")
    lineas.append("$a.Save()")

    return [
        "powershell", "-NoProfile", "-NonInteractive",
        "-ExecutionPolicy", "Bypass",
        "-Command", "; ".join(lineas),
    ]


def main() -> int:
    if os.name != "nt":
        print("Este script solo sirve en Windows.")
        return 1

    pythonw = buscar_pythonw()
    if pythonw is None:
        print(
            "\nNo se encuentra pythonw.exe junto a tu instalacion de Python.\n"
            "Reinstala Python desde python.org marcando 'Add Python to PATH'.\n"
        )
        return 1

    destino = escritorio() / "TAPIA.lnk"
    comando = comando_powershell(
        destino=destino,
        pythonw=pythonw,
        script=RAIZ / "scripts" / "tapia_app.py",
        directorio=RAIZ,
        icono=RAIZ / "Tapia_logo.ico",
    )

    resultado = subprocess.run(comando, capture_output=True, text=True)
    if resultado.returncode != 0 or not destino.exists():
        print("\nNo se pudo crear el acceso directo.")
        if resultado.stderr.strip():
            print(resultado.stderr.strip()[:500])
        print(
            "\nAlternativa manual: crea un acceso directo a\n"
            f"  {pythonw}\n"
            f"con el argumento\n"
            f'  "{RAIZ / "scripts" / "tapia_app.py"}"\n'
        )
        return 1

    print(f"\nAcceso directo creado: {destino}")
    print("Doble clic y TAPIA se abre en su propia ventana, sin consola.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
