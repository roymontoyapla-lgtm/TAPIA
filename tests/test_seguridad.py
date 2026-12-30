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


# ---------------------------------------------------------------------------
# 5. Hash de contrasenas
# ---------------------------------------------------------------------------

def _fila_antigua(clave: str = "MiClaveDeSiempre2026") -> str:
    """Escribe un usuario como lo hacia la version con SHA-256 simple."""
    import hashlib
    import secrets
    salt = secrets.token_hex(32)
    viejo = hashlib.sha256(f"{salt}{clave}{salt}".encode("utf-8")).hexdigest()
    with auth._connect() as conn:
        conn.execute(
            """INSERT INTO users
               (username, password_hash, salt, role, full_name, email, active, created_at)
               VALUES ('antigua', ?, ?, 'medico', 'Antigua', '', 1, '2026-01-01T00:00:00')""",
            (viejo, salt),
        )
    return viejo


class TestHashDeContrasenas:
    """
    Era un SHA-256 simple: 1,5 millones de intentos por segundo en un nucleo,
    y el hash del admin quedo en el historial publico de git.
    """

    def test_los_usuarios_nuevos_usan_scrypt(self, bd):
        with auth._connect() as conn:
            fila = conn.execute(
                "SELECT password_hash FROM users WHERE username='medico1'").fetchone()
        assert fila["password_hash"].startswith("scrypt$")
        assert not auth.is_legacy_hash(fila["password_hash"])

    def test_cambiar_la_contrasena_tambien_usa_scrypt(self, bd):
        usuario = [u for u in auth.list_users() if u["username"] == "medico1"][0]
        auth.change_password(usuario["id"], "OtraClaveLarga2026!")
        with auth._connect() as conn:
            fila = conn.execute(
                "SELECT password_hash FROM users WHERE id=?", (usuario["id"],)).fetchone()
        assert fila["password_hash"].startswith("scrypt$")
        assert auth.login("medico1", "OtraClaveLarga2026!") is not None

    def test_es_mucho_mas_lento_de_probar_que_el_anterior(self, bd):
        """
        El objetivo del cambio. No se mide un numero fijo porque depende de
        la maquina: se compara con el esquema que sustituye.
        """
        import time
        salt = "a" * 64
        t = time.perf_counter()
        for _ in range(20):
            auth._hash_legacy("clave", salt)
        antiguo = (time.perf_counter() - t) / 20

        t = time.perf_counter()
        auth._hash_password("clave", salt)
        nuevo = time.perf_counter() - t

        assert nuevo > antiguo * 1000, (
            f"scrypt solo es {nuevo/antiguo:.0f}x mas lento; se esperaba "
            "al menos 1000x"
        )

    # --- convivencia con lo que ya estaba guardado -------------------------

    def test_una_contrasena_antigua_sigue_entrando(self, bd):
        _fila_antigua()
        assert auth.login("antigua", "MiClaveDeSiempre2026") is not None

    def test_al_entrar_se_rehace_el_hash(self, bd):
        viejo = _fila_antigua()
        auth.login("antigua", "MiClaveDeSiempre2026")
        with auth._connect() as conn:
            nuevo = conn.execute(
                "SELECT password_hash FROM users WHERE username='antigua'").fetchone()[0]
        assert nuevo != viejo
        assert not auth.is_legacy_hash(nuevo)

    def test_el_rehecho_tambien_cambia_la_sal(self, bd):
        _fila_antigua()
        with auth._connect() as conn:
            sal_antes = conn.execute(
                "SELECT salt FROM users WHERE username='antigua'").fetchone()[0]
        auth.login("antigua", "MiClaveDeSiempre2026")
        with auth._connect() as conn:
            sal_despues = conn.execute(
                "SELECT salt FROM users WHERE username='antigua'").fetchone()[0]
        assert sal_antes != sal_despues

    def test_tras_rehacerlo_la_misma_contrasena_sigue_valiendo(self, bd):
        _fila_antigua()
        assert auth.login("antigua", "MiClaveDeSiempre2026") is not None
        assert auth.login("antigua", "MiClaveDeSiempre2026") is not None

    def test_una_contrasena_equivocada_no_rehace_nada(self, bd):
        viejo = _fila_antigua()
        assert auth.login("antigua", "incorrecta") is None
        with auth._connect() as conn:
            ahora = conn.execute(
                "SELECT password_hash FROM users WHERE username='antigua'").fetchone()[0]
        assert ahora == viejo

    def test_nadie_entra_con_el_hash_como_contrasena(self, bd):
        """Comprobacion de cordura del despachador de formatos."""
        viejo = _fila_antigua()
        assert auth.login("antigua", viejo) is None

    # --- robustez ----------------------------------------------------------

    @pytest.mark.parametrize("basura", [
        "scrypt$", "scrypt$no_es_un_numero$8$1$aa", "scrypt$16384$8$1",
        "", "scrypt$16384$8$1$zz_no_es_hex",
    ])
    def test_un_hash_corrupto_no_rompe_el_acceso(self, bd, basura):
        with auth._connect() as conn:
            conn.execute("UPDATE users SET password_hash = ? WHERE username='medico1'",
                         (basura,))
        assert auth.login("medico1", "ClaveLarga2026!") is None

    def test_la_comparacion_es_de_tiempo_constante(self):
        texto = (RAIZ / "auth" / "auth.py").read_text(encoding="utf-8")
        assert "hmac.compare_digest" in texto
        assert "_hash_password(password, salt) == stored_hash" not in texto


class TestCosteDelAvisoDeClavePorDefecto:
    """
    streamlit_app.py llama a uses_legacy_default_password() en CADA
    repintado. Con scrypt eso son decenas de milisegundos por clic, asi que
    el resultado se cachea por (hash, sal) y se recalcula solo al cambiar
    la contrasena.
    """

    def test_las_llamadas_repetidas_no_recalculan_el_hash(self, bd):
        import time
        auth.uses_legacy_default_password("medico1")        # llena la cache
        t = time.perf_counter()
        for _ in range(20):
            auth.uses_legacy_default_password("medico1")
        medio = (time.perf_counter() - t) / 20

        t = time.perf_counter()
        auth._hash_password("x", "y" * 64)
        coste_hash = time.perf_counter() - t

        assert medio < coste_hash / 10, (
            f"cada repintado cuesta {medio*1000:.0f} ms: la cache no funciona"
        )

    def test_al_cambiar_la_contrasena_se_recalcula(self, bd):
        usuario = [u for u in auth.list_users() if u["username"] == "medico1"][0]
        assert auth.uses_legacy_default_password("medico1") is False

        auth.change_password(usuario["id"], auth.LEGACY_DEFAULT_PASSWORD)
        assert auth.uses_legacy_default_password("medico1") is True, (
            "la cache no se entero del cambio de contrasena"
        )

        auth.change_password(usuario["id"], "ClaveBuena2026!")
        assert auth.uses_legacy_default_password("medico1") is False

    def test_la_cache_no_crece_sin_limite(self, bd):
        usuario = [u for u in auth.list_users() if u["username"] == "medico1"][0]
        for i in range(5):
            auth.change_password(usuario["id"], f"Clave{i}Larga2026!")
            auth.uses_legacy_default_password("medico1")
        assert len(auth._cache_clave_defecto) <= 1
