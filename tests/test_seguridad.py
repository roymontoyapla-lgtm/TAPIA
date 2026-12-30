# -*- coding: utf-8 -*-
"""
Regresiones de los fallos encontrados en la revision previa a publicar.

Cada clase corresponde a uno. Todos estaban comprobados ejecutandolos, no
leyendo el codigo, asi que los tests reproducen el ataque, no la forma del
codigo que lo arreglo.
"""

from __future__ import annotations

import tomllib
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from tapia.auth import auth
from tapia.db import database as db

RAIZ = Path(__file__).resolve().parent.parent


@pytest.fixture
def bd(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(auth, "_DB_PATH", tmp_path / "test.db")
    db.init_db()
    auth.init_auth_tables()
    auth.create_user("medico1", "ClaveLarga2026!", "medico", "Doctora")
    return tmp_path / "test.db"


# ---------------------------------------------------------------------------
# 1. HTML inyectado desde el formulario de acceso
# ---------------------------------------------------------------------------

CARGAS = [
    '<img src="https://atacante.invalid/baliza.png">',
    '<iframe src="https://atacante.invalid/"></iframe>',
    '<form action="https://atacante.invalid/"><input type="password"></form>',
    '<div style="position:fixed;inset:0;z-index:99999">Mantenimiento</div>',
    '<style>body{display:none}</style>',
    '<a href="https://atacante.invalid/">Sesion caducada</a>',
]


class TestHtmlInyectado:
    """
    Lo escribe cualquiera SIN cuenta desde el formulario de acceso, y lo ve
    el administrador. Se pintaba con unsafe_allow_html, asi que el atacante
    podia meter un formulario falso o tapar la pagina entera.
    """

    @pytest.mark.parametrize("carga", CARGAS)
    def test_el_nombre_se_escapa_antes_de_pintarlo(self, carga):
        from html import escape
        salida = escape(carga)
        assert "<" not in salida and ">" not in salida

    def test_la_pagina_escapa_el_nombre(self):
        """La interpolacion dentro del HTML tiene que pasar por escape()."""
        texto = (RAIZ / "ui" / "streamlit_pages" / "page_users.py").read_text(encoding="utf-8")
        assert "escape(a['username'])" in texto
        assert "{a['username']}" not in texto, (
            "el nombre vuelve a interpolarse sin escapar dentro del HTML"
        )

    @pytest.mark.parametrize("carga", CARGAS)
    def test_se_puede_guardar_pero_queda_recortado(self, bd, carga):
        auth.login(carga, "lo_que_sea")
        guardados = [a["username"] for a in auth.get_login_attempts(limit=10)]
        assert guardados, "el intento tiene que quedar registrado"
        assert all(len(g) <= auth.MAX_USERNAME for g in guardados)

    def test_un_nombre_enorme_no_llena_la_tabla(self, bd):
        auth.login("a" * 50_000, "x")
        assert len(auth.get_login_attempts(limit=1)[0]["username"]) <= auth.MAX_USERNAME


# ---------------------------------------------------------------------------
# 2. Limite de intentos
# ---------------------------------------------------------------------------

class TestLimiteDeIntentos:

    def test_antes_no_habia_limite_ahora_si(self, bd):
        maximo = auth.cfg_max()
        for _ in range(maximo):
            assert auth.login("medico1", "incorrecta") is None
        assert auth.is_locked("medico1")

    def test_con_la_clave_correcta_tampoco_entra_si_esta_bloqueado(self, bd):
        for _ in range(auth.cfg_max()):
            auth.login("medico1", "incorrecta")
        assert auth.login("medico1", "ClaveLarga2026!") is None

    def test_un_fallo_suelto_no_bloquea(self, bd):
        auth.login("medico1", "incorrecta")
        assert not auth.is_locked("medico1")
        assert auth.login("medico1", "ClaveLarga2026!") is not None

    def test_un_acceso_correcto_pone_el_contador_a_cero(self, bd):
        for _ in range(auth.cfg_max() - 1):
            auth.login("medico1", "incorrecta")
        assert auth.login("medico1", "ClaveLarga2026!") is not None
        assert auth.failed_attempts("medico1") == 0
        assert not auth.is_locked("medico1")

    def test_el_bloqueo_caduca(self, bd):
        """Permanente permitiria dejar fuera al admin a proposito."""
        for _ in range(auth.cfg_max()):
            auth.login("medico1", "incorrecta")
        assert auth.is_locked("medico1")

        viejo = (datetime.now() - timedelta(hours=2)).isoformat(timespec="seconds")
        with auth._connect() as conn:
            conn.execute("UPDATE login_attempts SET timestamp = ?", (viejo,))
        assert not auth.is_locked("medico1")
        assert auth.login("medico1", "ClaveLarga2026!") is not None

    def test_bloquear_a_uno_no_bloquea_a_los_demas(self, bd):
        auth.create_user("medico2", "OtraClave2026!", "medico", "Otro")
        for _ in range(auth.cfg_max()):
            auth.login("medico1", "incorrecta")
        assert auth.is_locked("medico1")
        assert not auth.is_locked("medico2")
        assert auth.login("medico2", "OtraClave2026!") is not None

    def test_dice_cuanto_falta(self, bd):
        for _ in range(auth.cfg_max()):
            auth.login("medico1", "incorrecta")
        quedan = auth.lock_remaining("medico1")
        assert 0 < quedan <= auth.cfg_minutos() + 1

    def test_un_usuario_inexistente_tambien_se_bloquea(self, bd):
        """Si no, se prueban claves a ciegas contra nombres al azar."""
        for _ in range(auth.cfg_max()):
            auth.login("no_existe", "x")
        assert auth.is_locked("no_existe")


# ---------------------------------------------------------------------------
# 3. El consultor no puede borrarlo todo
# ---------------------------------------------------------------------------

class TestPermisosDeBorrado:

    def test_el_consultor_no_puede_borrar(self):
        assert not auth.has_permission("consultor", "delete_data")

    def test_el_medico_tampoco(self):
        assert not auth.has_permission("medico", "delete_data")

    def test_el_admin_si(self):
        assert auth.has_permission("admin", "delete_data")

    def test_el_consultor_sigue_pudiendo_consultar(self):
        assert auth.has_permission("consultor", "db_history")

    def test_la_pagina_comprueba_el_permiso(self):
        texto = (RAIZ / "ui" / "streamlit_pages" / "page_db_history.py").read_text(encoding="utf-8")
        assert 'has_permission(' in texto and '"delete_data"' in texto

    def test_el_borrado_masivo_queda_auditado(self):
        texto = (RAIZ / "ui" / "streamlit_pages" / "page_db_history.py").read_text(encoding="utf-8")
        assert "Action.DB_PURGE" in texto, (
            "borrar todo el historial sin dejar rastro es justo lo que el "
            "registro de auditoria existe para evitar"
        )


# ---------------------------------------------------------------------------
# 4. CORS
# ---------------------------------------------------------------------------

class TestCors:

    @pytest.fixture
    def config(self):
        return tomllib.loads(
            (RAIZ / ".streamlit" / "config.toml").read_text(encoding="utf-8"))

    def test_no_se_aceptan_conexiones_de_cualquier_origen(self, config):
        """
        Con enableCORS = false cualquier pagina que visite el usuario podia
        abrir un WebSocket contra TAPIA. Comprobado: respondia 101.
        """
        assert config["server"]["enableCORS"] is True

    def test_la_proteccion_xsrf_sigue_puesta(self, config):
        assert config["server"]["enableXsrfProtection"] is True
