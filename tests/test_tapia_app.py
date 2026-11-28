# -*- coding: utf-8 -*-
"""
Tests del lanzador de escritorio (scripts/tapia_app.py).

Lo que importa aqui no es la ventana (eso depende de Windows), sino que el
servidor arranque, que se sepa cuando esta listo y que no quede colgado.
"""

from __future__ import annotations

import importlib.util
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def lanzador():
    spec = importlib.util.spec_from_file_location(
        "tapia_app", ROOT / "scripts" / "tapia_app.py"
    )
    modulo = importlib.util.module_from_spec(spec)
    sys.modules["tapia_app"] = modulo
    spec.loader.exec_module(modulo)
    return modulo


class TestPuerto:

    def test_devuelve_el_preferido_si_esta_libre(self, lanzador):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            libre = s.getsockname()[1]
        assert lanzador.puerto_libre(libre) == libre

    def test_salta_al_siguiente_si_esta_ocupado(self, lanzador):
        """Dos instancias de TAPIA no deben pelearse por el puerto."""
        with socket.socket() as ocupado:
            ocupado.bind(("127.0.0.1", 0))
            ocupado.listen(1)
            puerto = ocupado.getsockname()[1]
            assert lanzador.puerto_libre(puerto) == puerto + 1

    def test_avisa_si_no_hay_ninguno(self, lanzador, monkeypatch):
        class SocketOcupado:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def setsockopt(self, *a): pass
            def bind(self, *a): raise OSError("ocupado")

        monkeypatch.setattr(lanzador.socket, "socket", lambda *a, **k: SocketOcupado())
        with pytest.raises(SystemExit, match="puerto libre"):
            lanzador.puerto_libre(9000, intentos=3)


class TestVentana:

    def test_el_comando_abre_en_modo_aplicacion(self, lanzador, tmp_path):
        """--app es lo que quita la barra de direcciones y las pestanas."""
        cmd = lanzador.comando_ventana("msedge.exe", "http://localhost:8501", tmp_path)
        assert cmd[0] == "msedge.exe"
        assert "--app=http://localhost:8501" in cmd

    def test_usa_un_perfil_propio(self, lanzador, tmp_path):
        """
        Sin perfil propio, Edge entrega la ventana a una instancia ya
        abierta y el lanzador no se entera de cuando se cierra.
        """
        cmd = lanzador.comando_ventana("msedge.exe", "http://x", tmp_path)
        assert any(a.startswith("--user-data-dir=") for a in cmd)

    def test_prefiere_un_navegador_instalado(self, lanzador, monkeypatch, tmp_path):
        falso = tmp_path / "msedge.exe"
        falso.write_text("")
        monkeypatch.setattr(lanzador, "_CANDIDATOS_WINDOWS", [str(falso)])
        assert lanzador.buscar_navegador() == str(falso)

    def test_sin_navegador_devuelve_none(self, lanzador, monkeypatch):
        monkeypatch.setattr(lanzador, "_CANDIDATOS_WINDOWS", [])
        monkeypatch.setattr(lanzador.shutil, "which", lambda n: None)
        assert lanzador.buscar_navegador() is None


class TestEspera:

    def test_no_espera_si_el_servidor_ha_muerto(self, lanzador):
        """Antes esperaba el minuto y medio entero para nada."""
        muerto = subprocess.Popen([sys.executable, "-c", "raise SystemExit(1)"])
        muerto.wait()
        assert lanzador.esperar_servidor(
            "http://localhost:1/health", timeout=30, proceso=muerto
        ) is False

    def test_se_rinde_al_agotar_el_tiempo(self, lanzador):
        assert lanzador.esperar_servidor("http://localhost:1/health", timeout=1) is False


class TestArranque:

    def test_arranca_streamlit_y_responde(self, lanzador):
        """Prueba real: levanta el servidor, comprueba salud y lo para."""
        pytest.importorskip("streamlit")
        puerto = lanzador.puerto_libre(8750)
        servidor = lanzador.arrancar_streamlit(puerto)
        try:
            listo = lanzador.esperar_servidor(
                f"http://localhost:{puerto}/_stcore/health",
                timeout=90, proceso=servidor,
            )
            assert listo, "el servidor no llego a responder"
        finally:
            servidor.terminate()
            servidor.wait(timeout=15)
        assert servidor.poll() is not None

    def test_al_cerrar_la_ventana_se_para_el_servidor(self, lanzador, monkeypatch):
        """El fallo que haria que TAPIA quedase corriendo en segundo plano."""
        pytest.importorskip("streamlit")
        monkeypatch.setattr(lanzador, "buscar_navegador", lambda: "/bin/sleep")
        monkeypatch.setattr(lanzador, "comando_ventana",
                            lambda nav, url, perfil: ["/bin/sleep", "2"])

        vistos = []
        original = lanzador.arrancar_streamlit
        monkeypatch.setattr(lanzador, "arrancar_streamlit",
                            lambda p, raiz=lanzador.RAIZ: vistos.append(original(p, raiz)) or vistos[-1])

        assert lanzador.main([]) == 0
        assert vistos[0].poll() is not None, "el servidor sigue vivo"
