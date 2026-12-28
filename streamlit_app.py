# -*- coding: utf-8 -*-
"""
TAPIA - Streamlit entry point.
Ejecutar con:  streamlit run streamlit_app.py
"""

import base64
import importlib.util
import sys
from pathlib import Path

# El codigo importa con `tapia.core...`, pero el directorio clonado puede
# llamarse TAPIA, tapia-main o cualquier otra cosa segun el despliegue.
# Se registra esta carpeta como el paquete `tapia` antes de nada.
ROOT = Path(__file__).resolve().parent

if "tapia" not in sys.modules:
    _spec = importlib.util.spec_from_file_location(
        "tapia",
        ROOT / "__init__.py",
        submodule_search_locations=[str(ROOT)],
    )
    _module = importlib.util.module_from_spec(_spec)
    sys.modules["tapia"] = _module
    _spec.loader.exec_module(_module)

import streamlit as st
from tapia.core.config import cfg

# El icono de la pestana sale del propio logo; el emoji de hospital no
# distinguia TAPIA de ninguna otra pestana abierta.
_ICONO_PESTANA = Path(__file__).resolve().parent / "static" / "icono-192.png"

st.set_page_config(
    page_title=cfg.app.name,
    page_icon=str(_ICONO_PESTANA) if _ICONO_PESTANA.exists() else "🏥",
    layout="wide",
    # "auto": Streamlit la deja abierta en escritorio y la pliega en el
    # movil, donde ocuparia toda la pantalla.
    initial_sidebar_state="auto",
)

# Tema visual (tipografia, superficies y acentos)
from tapia.ui.theme import inject as inject_theme
# Icono y nombre al anadir la app a la pantalla de inicio del movil
from tapia.ui.movil import inject as inject_icono_movil

inject_theme()
inject_icono_movil()

# Inicializar BD y tablas al arrancar
from tapia.db import database as db
from tapia.compliance.audit import init_audit_table
from tapia.compliance.gdpr  import init_consent_table
from tapia.auth.auth        import init_auth_tables, has_permission, ROLES

db.init_db()
init_audit_table()
init_consent_table()
init_auth_tables()

# ---------------------------------------------------------------------------
# Login obligatorio
# ---------------------------------------------------------------------------
from tapia.ui.streamlit_pages.page_login import run as show_login

if not st.session_state.get("authenticated"):
    show_login()
    st.stop()

# ---------------------------------------------------------------------------
# Logo helper
# ---------------------------------------------------------------------------

def _logo_base64() -> str:
    """Logo en base64. Prefiere la version sin fondo, que se integra con el
    gris de la barra lateral; si no esta, usa el PNG original."""
    raiz = Path(__file__).resolve().parent
    logo_path = raiz / "Tapia_logo_transparente.png"
    if not logo_path.exists():
        logo_path = raiz / "Tapia_logo.png"
    if logo_path.exists():
        with open(logo_path, "rb") as f:
            return base64.b64encode(f.read()).decode()
    return ""

_logo_b64 = _logo_base64()

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

from tapia.ui.streamlit_pages import (
    page_triage, page_patients, page_history,
    page_db_history, page_compliance, page_about
)
from tapia.ui.streamlit_pages.page_users import run as page_users_run
from tapia.ui.streamlit_pages.page_patient_report import run as page_patient_report_run
from tapia.ui.streamlit_pages.page_lifestyle import run as page_lifestyle_run

role      = st.session_state.get("role", "consultor")
full_name = st.session_state.get("full_name", "Usuario")
role_label= ROLES.get(role, role)

# Paginas disponibles segun rol.
# Los nombres son los que ve el profesional: nada de jerga interna como
# "Historial BD", que solo significa algo para quien escribio el codigo.
all_pages = {
    "Triaje":                    (page_triage.run,         "triage"),
    "Pacientes":                 (page_patients.run,       "patients"),
    "Alimentación y ejercicio":  (page_lifestyle_run,      "lifestyle"),
    "Informe integral":          (page_patient_report_run, "patients"),
    "Consultas guardadas":       (page_db_history.run,     "db_history"),
    "Sesión actual":             (page_history.run,        "history"),
    "Protección de datos":       (page_compliance.run,     "compliance"),
    "Usuarios":                  (page_users_run,          "manage_users"),
    "Acerca de":                 (page_about.run,          "about"),
}

# La navegacion se agrupa por tipo de tarea: antes eran nueve entradas
# planas que mezclaban lo clinico, lo historico y lo administrativo.
GRUPOS_MENU = [
    ("Clínica",        ["Triaje", "Pacientes", "Alimentación y ejercicio",
                        "Informe integral"]),
    ("Historial",      ["Consultas guardadas", "Sesión actual"]),
    ("Administración", ["Protección de datos", "Usuarios", "Acerca de"]),
]

available = {
    name: fn for name, (fn, perm) in all_pages.items()
    if has_permission(role, perm)
}

with st.sidebar:
    if _logo_b64:
        st.markdown(
            f'<img src="data:image/png;base64,{_logo_b64}" '
            f'style="width:100%;max-width:220px;margin-bottom:8px;">',
            unsafe_allow_html=True,
        )
    else:
        st.markdown("## TAPIA")

    st.caption(f"v{cfg.app.version}")
    st.divider()

    # Info del usuario logueado
    st.markdown(f"**{full_name}**")
    st.caption(f"Rol: {role_label}")
    st.divider()

    # Menu con botones en vez de st.radio: no hay circulos de radio que
    # ocultar con CSS (lo que se rompia en cada version de Streamlit) y
    # permite encabezados de grupo.
    if st.session_state.get("pagina") not in available:
        st.session_state["pagina"] = next(iter(available))

    for titulo_grupo, etiquetas in GRUPOS_MENU:
        visibles = [e for e in etiquetas if e in available]
        if not visibles:
            continue
        st.caption(titulo_grupo)
        for etiqueta in visibles:
            activa = etiqueta == st.session_state["pagina"]
            if st.button(
                etiqueta,
                key=f"menu_{etiqueta}",
                use_container_width=True,
                type="primary" if activa else "secondary",
            ):
                st.session_state["pagina"] = etiqueta
                st.rerun()

    selected = st.session_state["pagina"]
    st.divider()

    # Boton de cerrar sesion
    if st.button("Cerrar sesión", use_container_width=True):
        for key in ["authenticated", "user", "username", "role", "full_name"]:
            st.session_state.pop(key, None)
        st.rerun()

    st.caption("Uso orientativo. No sustituye valoración clínica.")

# ---------------------------------------------------------------------------
# Renderizar pagina seleccionada
# ---------------------------------------------------------------------------

# Aviso si el usuario admin conserva la clave por defecto antigua, que era
# publica: no basta con cambiarla en el codigo para las bases ya creadas.
from tapia.auth.auth import uses_legacy_default_password

try:
    if uses_legacy_default_password():
        st.warning(
            "El usuario **admin** conserva la clave por defecto, que es publica. "
            "Cambiala en **Usuarios** antes de abrir TAPIA fuera de esta red."
        )
except Exception:
    pass

available[selected]()
