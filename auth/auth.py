# -*- coding: utf-8 -*-
"""
Sistema de autenticacion y roles para TAPIA.

Roles disponibles:
  - admin     : acceso total, gestion de usuarios
  - medico    : acceso a triaje, pacientes, historial
  - consultor : solo lectura (historial y graficas)

Las contrasenas se almacenan como hash SHA-256 + salt.
"""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

logger = logging.getLogger(__name__)

_DB_PATH = Path(__file__).resolve().parent.parent / "tapia_history.db"

ROLES = {
    "admin":     "Administrador",
    "medico":    "Medico",
    "consultor": "Consultor (solo lectura)",
}

# Permisos por rol
# "delete_data" cubre el borrado masivo y las rutas del servidor: el rol
# consultor es de solo consulta y llegaba a "Eliminar todos los registros"
# porque compartia el permiso db_history con los demas.
# Tope del nombre que se guarda en login_attempts.
MAX_USERNAME = 64

PERMISSIONS = {
    "admin": {
        "triage", "patients", "history", "db_history",
        "compliance", "about", "manage_users", "lifestyle",
        "delete_data",
    },
    "medico": {
        "triage", "patients", "history", "db_history",
        "compliance", "about", "lifestyle",
    },
    "consultor": {
        "history", "db_history", "about",
    },
}


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(_DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Esquema
# ---------------------------------------------------------------------------

def init_auth_tables() -> None:
    """Crea las tablas de usuarios y sesiones. Idempotente."""
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                username     TEXT    NOT NULL UNIQUE,
                password_hash TEXT   NOT NULL,
                salt         TEXT    NOT NULL,
                role         TEXT    NOT NULL DEFAULT 'medico',
                full_name    TEXT,
                email        TEXT,
                active       INTEGER NOT NULL DEFAULT 1,
                created_at   TEXT    NOT NULL,
                last_login   TEXT
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_users_username ON users(username)"
        )
        conn.execute("""
            CREATE TABLE IF NOT EXISTS login_attempts (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                username   TEXT NOT NULL,
                success    INTEGER NOT NULL,
                timestamp  TEXT NOT NULL,
                ip_hint    TEXT
            )
        """)

    # Crear usuario admin por defecto si no existe ninguno
    _ensure_default_admin()
    logger.debug("Tablas de autenticacion inicializadas.")


# Clave que se creaba por defecto en versiones anteriores. Figuraba en el
# codigo (publico) y en la propia pantalla de login, asi que no era secreta.
# Se conserva solo para poder avisar a quien siga usandola.
LEGACY_DEFAULT_PASSWORD = "tapia1234"


def _ensure_default_admin() -> None:
    """
    Crea el usuario admin la primera vez, si no hay ninguno.

    La clave sale de TAPIA_ADMIN_PASSWORD. Si esa variable no esta definida
    se genera una aleatoria y se escribe en el log de arranque: antes habia
    una fija en el codigo, que al ser el repositorio publico equivalia a no
    tener contrasena.
    """
    with _connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count:
            return

        desde_entorno = os.getenv("TAPIA_ADMIN_PASSWORD", "").strip()
        password = desde_entorno or secrets.token_urlsafe(12)
        _create_user_internal(conn, "admin", password, "admin", "Administrador")

    if desde_entorno:
        logger.info("Usuario admin creado con la clave de TAPIA_ADMIN_PASSWORD.")
    else:
        # Se muestra una unica vez, al crear la base de datos
        logger.warning(
            "\n%s\n  Usuario admin creado.\n"
            "    usuario: admin\n"
            "    clave  : %s\n"
            "  Anotala y cambiala desde la pagina Usuarios.\n%s",
            "=" * 60, password, "=" * 60,
        )


def uses_legacy_default_password(username: str = "admin") -> bool:
    """
    Indica si ese usuario conserva la clave por defecto antigua, para poder
    avisarlo en la interfaz. Devuelve False si el usuario no existe.
    """
    with _connect() as conn:
        fila = conn.execute(
            "SELECT password_hash, salt FROM users WHERE username = ?", (username,)
        ).fetchone()
    if not fila:
        return False
    return _verify_password(LEGACY_DEFAULT_PASSWORD, fila["salt"], fila["password_hash"])


def _create_user_internal(
    conn: sqlite3.Connection,
    username: str,
    password: str,
    role: str,
    full_name: str = "",
    email: str = "",
) -> None:
    salt = secrets.token_hex(32)
    pwd_hash = _hash_password(password, salt)
    now = datetime.now().isoformat(timespec="seconds")
    conn.execute(
        """INSERT INTO users
           (username, password_hash, salt, role, full_name, email, active, created_at)
           VALUES (?,?,?,?,?,?,1,?)""",
        (username.lower().strip(), pwd_hash, salt, role, full_name, email, now),
    )


# ---------------------------------------------------------------------------
# Hashing
# ---------------------------------------------------------------------------

def _hash_password(password: str, salt: str) -> str:
    combined = f"{salt}{password}{salt}"
    return hashlib.sha256(combined.encode("utf-8")).hexdigest()


def _verify_password(password: str, salt: str, stored_hash: str) -> bool:
    return _hash_password(password, salt) == stored_hash


# ---------------------------------------------------------------------------
# Limite de intentos
#
# La tabla login_attempts existia pero solo se escribia y se mostraba: nadie
# la consultaba, asi que se podian probar contrasenas sin freno. El bloqueo
# es por usuario y temporal; permanente permitiria dejar fuera al admin de
# verdad sin mas que fallar N veces a proposito.
# ---------------------------------------------------------------------------

def _limites() -> tuple:
    """(intentos permitidos, minutos de bloqueo) desde config.yaml."""
    try:
        from ..core.config import cfg
        return int(cfg.auth.max_intentos), int(cfg.auth.bloqueo_minutos)
    except Exception:
        return 5, 15


def cfg_max() -> int:
    """Intentos permitidos antes de bloquear."""
    return _limites()[0]


def cfg_minutos() -> int:
    """Minutos que dura el bloqueo."""
    return _limites()[1]


def failed_attempts(username: str, minutes: Optional[int] = None) -> int:
    """Fallos seguidos de ese usuario dentro de la ventana."""
    if minutes is None:
        _, minutes = _limites()
    desde = (datetime.now() - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    with _connect() as conn:
        fila = conn.execute(
            """SELECT COUNT(*) AS n FROM login_attempts
               WHERE username = ? AND success = 0 AND timestamp >= ?
                 AND timestamp > COALESCE(
                     (SELECT MAX(timestamp) FROM login_attempts
                      WHERE username = ? AND success = 1), '')""",
            (username, desde, username),
        ).fetchone()
    return int(fila["n"])


def lock_remaining(username: str) -> int:
    """
    Minutos que faltan para poder volver a intentarlo. 0 si no esta
    bloqueado.
    """
    username = username.lower().strip()
    maximo, minutos = _limites()
    if failed_attempts(username, minutos) < maximo:
        return 0
    with _connect() as conn:
        fila = conn.execute(
            """SELECT MAX(timestamp) AS t FROM login_attempts
               WHERE username = ? AND success = 0""",
            (username,),
        ).fetchone()
    if not fila or not fila["t"]:
        return 0
    ultimo = datetime.fromisoformat(fila["t"])
    quedan = (ultimo + timedelta(minutes=minutos) - datetime.now()).total_seconds() / 60
    return max(0, int(quedan) + 1)


def is_locked(username: str) -> bool:
    return lock_remaining(username) > 0


# ---------------------------------------------------------------------------
# Autenticacion
# ---------------------------------------------------------------------------

def login(username: str, password: str) -> Optional[Dict[str, Any]]:
    """
    Verifica las credenciales. Devuelve el dict del usuario si son correctas,
    None si no. Registra el intento.
    """
    # Se recorta antes de guardar: lo escribe cualquiera sin estar
    # autenticado y acaba en la tabla que ve el administrador.
    username = username.lower().strip()[:MAX_USERNAME]
    now = datetime.now().isoformat(timespec="seconds")

    if is_locked(username):
        logger.warning("Acceso bloqueado por intentos fallidos: %s", username)
        return None

    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? AND active = 1",
            (username,),
        ).fetchone()

        if row is None:
            conn.execute(
                "INSERT INTO login_attempts (username, success, timestamp) VALUES (?,0,?)",
                (username, now),
            )
            return None

        if not _verify_password(password, row["salt"], row["password_hash"]):
            conn.execute(
                "INSERT INTO login_attempts (username, success, timestamp) VALUES (?,0,?)",
                (username, now),
            )
            logger.warning("Intento de login fallido para: %s", username)
            return None

        # Login correcto
        conn.execute(
            "UPDATE users SET last_login = ? WHERE id = ?",
            (now, row["id"]),
        )
        conn.execute(
            "INSERT INTO login_attempts (username, success, timestamp) VALUES (?,1,?)",
            (username, now),
        )
        logger.info("Login correcto: %s (%s)", username, row["role"])
        return dict(row)


def has_permission(role: str, permission: str) -> bool:
    return permission in PERMISSIONS.get(role, set())


# ---------------------------------------------------------------------------
# Gestion de usuarios
# ---------------------------------------------------------------------------

def create_user(
    username: str,
    password: str,
    role: str,
    full_name: str = "",
    email: str = "",
) -> bool:
    """Crea un nuevo usuario. Devuelve True si se creo, False si ya existe."""
    if role not in ROLES:
        raise ValueError(f"Rol invalido: {role}. Roles validos: {list(ROLES.keys())}")
    try:
        with _connect() as conn:
            _create_user_internal(conn, username, password, role, full_name, email)
        logger.info("Usuario creado: %s (%s)", username, role)
        return True
    except sqlite3.IntegrityError:
        return False  # Ya existe


def list_users() -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, username, role, full_name, email, active, created_at, last_login "
            "FROM users ORDER BY created_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def update_user(
    user_id: int,
    role: Optional[str] = None,
    full_name: Optional[str] = None,
    email: Optional[str] = None,
    active: Optional[bool] = None,
) -> bool:
    fields, values = [], []
    if role      is not None: fields.append("role = ?");      values.append(role)
    if full_name is not None: fields.append("full_name = ?"); values.append(full_name)
    if email     is not None: fields.append("email = ?");     values.append(email)
    if active    is not None: fields.append("active = ?");    values.append(1 if active else 0)
    if not fields:
        return False
    values.append(user_id)
    with _connect() as conn:
        cur = conn.execute(
            f"UPDATE users SET {', '.join(fields)} WHERE id = ?", values
        )
    return cur.rowcount > 0


def change_password(user_id: int, new_password: str) -> bool:
    salt     = secrets.token_hex(32)
    pwd_hash = _hash_password(new_password, salt)
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE users SET password_hash = ?, salt = ? WHERE id = ?",
            (pwd_hash, salt, user_id),
        )
    return cur.rowcount > 0


def delete_user(user_id: int) -> bool:
    with _connect() as conn:
        cur = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    return cur.rowcount > 0


def get_login_attempts(limit: int = 50) -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM login_attempts ORDER BY timestamp DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]
