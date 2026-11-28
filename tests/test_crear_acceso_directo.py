# -*- coding: utf-8 -*-
"""
Tests del creador del acceso directo (scripts/crear_acceso_directo.py).

PowerShell bloquea por defecto los ficheros .ps1, asi que el acceso directo
se crea con un comando en linea. Aqui se fija ese detalle y el entrecomillado,
que es donde fallan las rutas con espacios o apostrofos.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def creador():
    spec = importlib.util.spec_from_file_location(
        "crear_acceso_directo", ROOT / "scripts" / "crear_acceso_directo.py"
    )
    modulo = importlib.util.module_from_spec(spec)
    sys.modules["crear_acceso_directo"] = modulo
    spec.loader.exec_module(modulo)
    return modulo


def _comando(creador, **kw):
    args = dict(
        destino=Path(r"C:\Users\Roy\Desktop\TAPIA.lnk"),
        pythonw=Path(r"C:\Python\pythonw.exe"),
        script=Path(r"C:\Users\Roy\TAPIA\scripts\tapia_app.py"),
        directorio=Path(r"C:\Users\Roy\TAPIA"),
        icono=None,
    )
    args.update(kw)
    return creador.comando_powershell(**args)


class TestComandoPowerShell:

    def test_evita_la_politica_de_ejecucion(self, creador):
        """
        -Command, no -File: la politica que bloquea los .ps1 se aplica a los
        ficheros de script, no a los comandos sueltos.
        """
        cmd = _comando(creador)
        assert "-Command" in cmd
        assert "-File" not in cmd
        assert "Bypass" in cmd

    def test_no_abre_dialogos_ni_carga_el_perfil(self, creador):
        cmd = _comando(creador)
        assert "-NoProfile" in cmd
        assert "-NonInteractive" in cmd

    def test_apunta_a_pythonw_y_al_lanzador(self, creador):
        guion = _comando(creador)[-1]
        assert r"C:\Python\pythonw.exe" in guion
        assert "tapia_app.py" in guion
        assert "$a.Save()" in guion

    def test_la_ruta_del_script_va_entre_comillas(self, creador):
        """Sin comillas, una ruta con espacios se parte en dos argumentos."""
        guion = _comando(creador)[-1]
        assert '"C:\\Users\\Roy\\TAPIA\\scripts\\tapia_app.py"' in guion

    def test_escapa_los_apostrofos_de_la_ruta(self, creador):
        """Una carpeta tipo C:\\Users\\O'Brien rompe la cadena de PowerShell."""
        guion = _comando(creador, directorio=Path(r"C:\Users\O'Brien\TAPIA"))[-1]
        assert "O''Brien" in guion

    def test_incluye_el_icono_si_existe(self, creador, tmp_path):
        icono = tmp_path / "Tapia_logo.ico"
        icono.write_bytes(b"x")
        guion = _comando(creador, icono=icono)[-1]
        assert "IconLocation" in guion

    def test_omite_el_icono_si_falta(self, creador, tmp_path):
        guion = _comando(creador, icono=tmp_path / "no_existe.ico")[-1]
        assert "IconLocation" not in guion


class TestBusquedaDePythonw:

    def test_prefiere_el_de_al_lado_del_interprete(self, creador, tmp_path, monkeypatch):
        interprete = tmp_path / "python.exe"
        interprete.write_text("")
        (tmp_path / "pythonw.exe").write_text("")
        monkeypatch.setattr(creador.sys, "executable", str(interprete))
        assert creador.buscar_pythonw() == tmp_path / "pythonw.exe"

    def test_recurre_al_path(self, creador, tmp_path, monkeypatch):
        monkeypatch.setattr(creador.sys, "executable", str(tmp_path / "python.exe"))
        monkeypatch.setattr(creador.shutil, "which",
                            lambda n: r"C:\otro\pythonw.exe" if n == "pythonw" else None)
        assert creador.buscar_pythonw() == Path(r"C:\otro\pythonw.exe")

    def test_devuelve_none_si_no_hay(self, creador, tmp_path, monkeypatch):
        monkeypatch.setattr(creador.sys, "executable", str(tmp_path / "python.exe"))
        monkeypatch.setattr(creador.shutil, "which", lambda n: None)
        assert creador.buscar_pythonw() is None


class TestEscritorio:

    def test_encuentra_el_escritorio_en_espanol(self, creador, tmp_path, monkeypatch):
        (tmp_path / "Escritorio").mkdir()
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        assert creador.escritorio() == tmp_path / "Escritorio"

    def test_prefiere_desktop_si_existen_los_dos(self, creador, tmp_path, monkeypatch):
        (tmp_path / "Desktop").mkdir()
        (tmp_path / "Escritorio").mkdir()
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        assert creador.escritorio() == tmp_path / "Desktop"
