# -*- coding: utf-8 -*-
"""
Lanzador de TAPIA como aplicacion de escritorio.

Arranca el servidor sin consola y abre TAPIA en una ventana propia, sin
barra de direcciones ni pestanas. Al cerrar la ventana se detiene tambien
el servidor.

Se ejecuta con pythonw.exe para que no aparezca ninguna consola:

    pythonw.exe scripts\\tapia_app.py

El acceso directo del escritorio lo crea scripts/crear_acceso_directo.ps1.
Para ver los mensajes por consola (util si algo falla), se puede lanzar con
python.exe en vez de pythonw.exe.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import List, Optional

RAIZ = Path(__file__).resolve().parent.parent
PUERTO_PREFERIDO = 8501
ESPERA_MAXIMA = 90          # segundos que se le dan al servidor para arrancar

# Navegadores que admiten modo aplicacion (ventana sin barra de direcciones)
_CANDIDATOS_WINDOWS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]
_CANDIDATOS_PATH = ["msedge", "microsoft-edge", "google-chrome", "chromium", "chromium-browser"]


# ---------------------------------------------------------------------------
# Puerto
# ---------------------------------------------------------------------------

def puerto_libre(preferido: int = PUERTO_PREFERIDO, intentos: int = 20) -> int:
    """
    Devuelve el primer puerto libre a partir del preferido, para no chocar
    con otra instancia de TAPIA ya abierta.
    """
    for puerto in range(preferido, preferido + intentos):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", puerto))
                return puerto
            except OSError:
                continue
    raise SystemExit(
        f"No hay ningun puerto libre entre {preferido} y {preferido + intentos - 1}."
    )


# ---------------------------------------------------------------------------
# Navegador en modo aplicacion
# ---------------------------------------------------------------------------

def buscar_navegador() -> Optional[str]:
    """Ruta a un navegador que admita --app, o None si no hay ninguno."""
    for ruta in _CANDIDATOS_WINDOWS:
        if Path(ruta).exists():
            return ruta
    for nombre in _CANDIDATOS_PATH:
        encontrado = shutil.which(nombre)
        if encontrado:
            return encontrado
    return None


def carpeta_perfil() -> Path:
    """
    Perfil propio del navegador para TAPIA.

    Sin el, Edge o Chrome entregarian la ventana a una instancia ya abierta
    y el proceso terminaria de inmediato: no sabriamos cuando se cierra la
    ventana y el servidor quedaria colgado.
    """
    base = os.getenv("LOCALAPPDATA") or os.getenv("XDG_CACHE_HOME") or str(Path.home())
    return Path(base) / "TAPIA" / "ventana"


def comando_ventana(navegador: str, url: str, perfil: Path) -> List[str]:
    """Comando para abrir la url como ventana de aplicacion."""
    return [
        navegador,
        f"--app={url}",
        f"--user-data-dir={perfil}",
        "--no-first-run",
        "--no-default-browser-check",
        "--window-size=1280,900",
    ]


# ---------------------------------------------------------------------------
# Servidor
# ---------------------------------------------------------------------------

def arrancar_streamlit(puerto: int, raiz: Path = RAIZ) -> subprocess.Popen:
    """Arranca Streamlit en segundo plano, sin ventana de consola."""
    comando = [
        sys.executable, "-m", "streamlit", "run", str(raiz / "streamlit_app.py"),
        "--server.port", str(puerto),
        "--server.headless", "true",          # la ventana la abrimos nosotros
        "--browser.gatherUsageStats", "false",
    ]
    extra = {}
    if os.name == "nt":
        # Sin esto aparecerian consolas sueltas detras de la ventana
        extra["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return subprocess.Popen(
        comando, cwd=str(raiz),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        **extra,
    )


def esperar_servidor(url: str, timeout: int = ESPERA_MAXIMA,
                     proceso: Optional[subprocess.Popen] = None) -> bool:
    """
    Espera a que el servidor responda. Devuelve False si se agota el tiempo
    o si el proceso muere por el camino (asi no se espera en balde).
    """
    limite = time.monotonic() + timeout
    while time.monotonic() < limite:
        if proceso is not None and proceso.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=2) as respuesta:
                if respuesta.status == 200:
                    return True
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.4)
    return False


# ---------------------------------------------------------------------------
# Arranque
# ---------------------------------------------------------------------------

def main(argv: Optional[List[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    abrir = "--no-abrir" not in argv

    puerto = puerto_libre()
    url    = f"http://localhost:{puerto}"

    servidor = arrancar_streamlit(puerto)
    listo = esperar_servidor(f"{url}/_stcore/health", proceso=servidor)

    if not listo:
        servidor.terminate()
        print(
            "TAPIA no ha llegado a arrancar.\n"
            "Comprueba las dependencias con:  python -m pip install -r requirements.txt",
            file=sys.stderr,
        )
        return 1

    if not abrir:
        print(f"TAPIA escuchando en {url} (no se abre ventana).")
        servidor.wait()
        return 0

    navegador = buscar_navegador()
    try:
        if navegador:
            perfil = carpeta_perfil()
            perfil.mkdir(parents=True, exist_ok=True)
            ventana = subprocess.Popen(comando_ventana(navegador, url, perfil))
            ventana.wait()          # al cerrar la ventana se sigue adelante
        else:
            # Sin Edge ni Chrome: se abre el navegador por defecto y el
            # servidor queda en marcha hasta que se cierre el proceso.
            import webbrowser
            webbrowser.open(url)
            servidor.wait()
    finally:
        if servidor.poll() is None:
            servidor.terminate()
            try:
                servidor.wait(timeout=10)
            except subprocess.TimeoutExpired:
                servidor.kill()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
