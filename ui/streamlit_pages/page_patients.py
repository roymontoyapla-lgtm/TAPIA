# -*- coding: utf-8 -*-
"""
Pacientes: el punto de partida de la consulta.

Antes era una lista plana de expanders, uno por paciente, que ademas dibujaba
las graficas de TODOS a la vez. Con dos o mas pacientes la pagina se caia
entera (dos st.selectbox identicos -> StreamlitDuplicateElementId) y no habia
forma de llegar al triaje de alguien sin volver a escribir su nombre a mano.

Ahora: se busca, se elige UN paciente y se actua sobre el.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import streamlit as st

from ...core.triage import URGENCY_LABELS
from ...db import database as db
from ..session import go_to, index_of_patient, init, set_patient
from ..theme import URGENCIA

try:
    import pandas as pd
    import plotly.graph_objects as go
    CHARTS_OK = True
except ImportError:
    CHARTS_OK = False


# ---------------------------------------------------------------------------
# Datos
# ---------------------------------------------------------------------------

def _resumen(paciente: Dict[str, Any]) -> Dict[str, Any]:
    """Una fila de la lista: lo justo para decidir a quien abrir."""
    stats   = db.get_wearable_stats(paciente["id"])
    triajes = db.get_by_patient(paciente["id"])
    ultimo  = triajes[0] if triajes else None
    return {
        **paciente,
        "dias_wearable": stats["total_days"],
        "ultimo_dato":   stats["last_date"][:10] if stats["last_date"] != "N/D" else "",
        "n_triajes":     len(triajes),
        "ultimo_triaje": ultimo.created_at[:10] if ultimo else "",
        "bucket":        ultimo.final_bucket if ultimo else "",
        "triajes":       triajes,
        "stats":         stats,
    }


def _coincide(ficha: Dict[str, Any], consulta: str) -> bool:
    return consulta.lower().strip() in str(ficha.get("name", "")).lower()


# ---------------------------------------------------------------------------
# Lista
# ---------------------------------------------------------------------------

def _tabla(fichas: List[Dict[str, Any]]) -> None:
    """Vista de conjunto. Sin ella hay que abrir uno a uno para comparar."""
    filas = [{
        "Paciente":  f["name"],
        "Edad":      f.get("age") or "",
        "Prioridad": URGENCY_LABELS.get(f["bucket"], "") if f["bucket"] else "sin triaje",
        "Último triaje": f["ultimo_triaje"] or "—",
        "Días de wearable": f["dias_wearable"],
        "Último dato": f["ultimo_dato"] or "—",
    } for f in fichas]

    if CHARTS_OK:
        st.dataframe(pd.DataFrame(filas), use_container_width=True, hide_index=True)
    else:
        for fila in filas:
            st.write(" | ".join(f"{k}: {v}" for k, v in fila.items()))


def _elegir(fichas: List[Dict[str, Any]]) -> Dict[str, Any]:
    etiquetas = {
        f"{f['name']} ({f.get('age') or '?'} años, {f.get('sex') or '?'})": f
        for f in fichas
    }
    elegida = st.selectbox(
        "Paciente",
        list(etiquetas),
        index=index_of_patient(fichas),
        key="pacientes_selector",
    )
    ficha = etiquetas[elegida]
    set_patient(ficha["id"])
    return ficha


# ---------------------------------------------------------------------------
# Ficha del paciente
# ---------------------------------------------------------------------------

def _cabecera(ficha: Dict[str, Any]) -> None:
    c1, c2, c3 = st.columns(3)

    if ficha["bucket"]:
        color = URGENCIA.get(ficha["bucket"], "#555")
        c1.markdown(
            f"<div style='font-size:.82rem;color:#6e6e73;'>Última prioridad</div>"
            f"<div style='font-size:1.4rem;font-weight:600;color:{color};'>"
            f"{URGENCY_LABELS.get(ficha['bucket'], ficha['bucket'])}</div>"
            f"<div style='font-size:.82rem;color:#6e6e73;'>{ficha['ultimo_triaje']}</div>",
            unsafe_allow_html=True,
        )
    else:
        c1.metric("Última prioridad", "—", delta="sin triajes", delta_color="off")

    c2.metric("Triajes", ficha["n_triajes"],
              delta=f"desde {ficha['triajes'][-1].created_at[:10]}" if ficha["triajes"] else "ninguno",
              delta_color="off")
    c3.metric("Días de wearable", ficha["dias_wearable"],
              delta=f"último: {ficha['ultimo_dato']}" if ficha["ultimo_dato"] else "sin datos",
              delta_color="off")


def _acciones(ficha: Dict[str, Any], role: str) -> None:
    """Lo que se puede hacer con este paciente, sin reescribir su nombre."""
    from ...auth.auth import has_permission

    st.markdown("**Acciones**")
    destinos = [
        ("Nuevo triaje",             "Triaje",                   "triage"),
        ("Alimentación y ejercicio", "Alimentación y ejercicio", "lifestyle"),
        ("Informe integral",         "Informe integral",         "patients"),
    ]
    permitidos = [d for d in destinos if has_permission(role, d[2])]
    if not permitidos:
        st.caption("Tu rol no permite abrir ninguna de estas secciones.")
        return

    for col, (etiqueta, pagina, _) in zip(st.columns(len(permitidos)), permitidos):
        if col.button(etiqueta, key=f"ir_{pagina}_{ficha['id']}",
                      use_container_width=True):
            go_to(pagina, ficha["id"])


def _triajes(ficha: Dict[str, Any]) -> None:
    triajes = ficha["triajes"]
    if not triajes:
        st.caption("Este paciente no tiene ningún triaje guardado.")
        return

    st.markdown("**Triajes guardados**")
    etiquetas = {
        f"{t.created_at[:10]} — {URGENCY_LABELS.get(t.final_bucket, t.final_bucket)}"
        f" (score {t.local_score})": t
        for t in triajes
    }
    elegida = st.selectbox("Ver informe de", list(etiquetas),
                           key=f"triaje_sel_{ficha['id']}")
    triaje = etiquetas[elegida]

    st.code(triaje.report_text, language=None)
    st.download_button(
        "Descargar este informe",
        data=triaje.report_text.encode("utf-8"),
        file_name=f"tapia_{ficha['name'].replace(' ', '_')}_{triaje.created_at[:10]}.txt",
        mime="text/plain",
        key=f"dl_{ficha['id']}_{triaje.id}",
    )


def _graficas(patient_id: int) -> None:
    """
    Series del wearable. Un unico selector por pagina: antes se creaba uno por
    paciente y Streamlit los rechazaba por ID repetido.
    """
    if not CHARTS_OK:
        st.info("Instala plotly y pandas para ver las gráficas.")
        return

    registros = db.get_wearable_history(patient_id)
    if not registros:
        st.caption("No hay datos de wearable guardados para este paciente.")
        return

    df = pd.DataFrame([{
        "fecha":     r.get("fecha"),
        "fc":        r.get("pulso_reposo_bpm_media"),
        "pasos":     r.get("pasos"),
        "sueno":     r.get("sueno_asleep_horas"),
        "ejercicio": r.get("min_ejercicio"),
    } for r in registros])
    df["fecha"] = pd.to_datetime(df["fecha"])
    for col in ["fc", "pasos", "sueno", "ejercicio"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.sort_values("fecha")

    ventana = st.selectbox(
        "Ventana temporal",
        ["Últimos 30 días", "Últimas 8 semanas", "Todo el historial"],
        key=f"ventana_{patient_id}",
    )
    if ventana == "Últimos 30 días":
        df = df[df["fecha"] >= df["fecha"].max() - pd.Timedelta(days=30)]
    elif ventana == "Últimas 8 semanas":
        df = df[df["fecha"] >= df["fecha"].max() - pd.Timedelta(days=56)]

    if df.empty:
        st.caption("No hay datos en esa ventana.")
        return

    st.caption(f"{len(df)} días | {df['fecha'].min().date()} a {df['fecha'].max().date()}")

    c1, c2 = st.columns(2)
    with c1:
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=df["fecha"], y=df["fc"], mode="lines+markers",
                                 line=dict(color="#e74c3c", width=2)))
        fig.add_hline(y=90, line_dash="dot", line_color="#c0392b",
                      annotation_text="Umbral 90 bpm")
        fig.update_layout(title="FC en reposo (bpm)", height=280,
                          margin=dict(t=40, b=20), plot_bgcolor="#fafafa")
        st.plotly_chart(fig, use_container_width=True)

        colores = ["#e67e22" if v < 3000 else "#2980b9" for v in df["pasos"].fillna(3000)]
        fig2 = go.Figure()
        fig2.add_bar(x=df["fecha"], y=df["pasos"], marker_color=colores)
        fig2.add_hline(y=3000, line_dash="dot", line_color="#e67e22",
                       annotation_text="3.000 pasos")
        fig2.update_layout(title="Pasos diarios", height=280,
                           margin=dict(t=40, b=20), plot_bgcolor="#fafafa")
        st.plotly_chart(fig2, use_container_width=True)
    with c2:
        colores2 = ["#c0392b" if v < 6 else "#27ae60" for v in df["sueno"].fillna(6)]
        fig3 = go.Figure()
        fig3.add_bar(x=df["fecha"], y=df["sueno"], marker_color=colores2)
        fig3.add_hline(y=6, line_dash="dot", line_color="#e74c3c",
                       annotation_text="Mínimo 6h")
        fig3.update_layout(title="Horas de sueño", height=280,
                           margin=dict(t=40, b=20), plot_bgcolor="#fafafa")
        st.plotly_chart(fig3, use_container_width=True)

        fig4 = go.Figure()
        fig4.add_trace(go.Scatter(x=df["fecha"], y=df["ejercicio"], mode="lines+markers",
                                  line=dict(color="#8e44ad", width=2), fill="tozeroy",
                                  fillcolor="rgba(142,68,173,0.1)"))
        fig4.update_layout(title="Minutos de ejercicio", height=280,
                           margin=dict(t=40, b=20), plot_bgcolor="#fafafa")
        st.plotly_chart(fig4, use_container_width=True)


def _borrado(ficha: Dict[str, Any]) -> None:
    """
    Borrado en dos pasos. Antes bastaba un clic para perder el historial
    completo de un paciente sin que nadie preguntara nada.
    """
    clave = f"confirmar_borrado_{ficha['id']}"

    with st.expander("Eliminar los datos de este paciente"):
        st.warning(
            f"Se borrarán los {ficha['n_triajes']} triaje(s) y los "
            f"{ficha['dias_wearable']} días de wearable de **{ficha['name']}**. "
            "No se puede deshacer."
        )
        if not st.session_state.get(clave):
            if st.button("Eliminar", key=f"pedir_{ficha['id']}"):
                st.session_state[clave] = True
                st.rerun()
            return

        st.error("Confirma para borrar definitivamente.")
        c1, c2 = st.columns(2)
        if c1.button("Sí, eliminar", key=f"si_{ficha['id']}", type="primary"):
            resultado = db.delete_patient_data(ficha["id"])
            st.session_state.pop(clave, None)
            set_patient(None)
            st.success(
                f"Eliminados: {resultado['triages']} triaje(s) y "
                f"{resultado['wearable_days']} días de wearable."
            )
            st.rerun()
        if c2.button("Cancelar", key=f"no_{ficha['id']}"):
            st.session_state.pop(clave, None)
            st.rerun()


# ---------------------------------------------------------------------------

def run() -> None:
    init()
    db.init_db()
    role = st.session_state.get("role", "consultor")

    st.title("Gestión de pacientes")
    st.caption(
        "Busca un paciente, mira cómo está y abre desde aquí su triaje, "
        "su plan o su informe."
    )

    pacientes = db.list_patients()
    if not pacientes:
        st.info("Todavía no hay pacientes. Se crean al guardar el primer triaje.")
        if st.button("Ir a Triaje", type="primary"):
            go_to("Triaje")
        return

    fichas = [_resumen(p) for p in pacientes]

    consulta = st.text_input(
        "Buscar por nombre",
        placeholder="Escribe parte del nombre...",
        key="pacientes_buscar",
    )
    visibles = [f for f in fichas if _coincide(f, consulta)] if consulta.strip() else fichas

    if not visibles:
        st.info(f"Ningún paciente coincide con «{consulta.strip()}».")
        return

    st.caption(
        f"{len(visibles)} de {len(fichas)} paciente(s)" if consulta.strip()
        else f"{len(fichas)} paciente(s) registrados"
    )
    _tabla(visibles)

    st.divider()
    ficha = _elegir(visibles)
    _cabecera(ficha)
    _acciones(ficha, role)
    st.divider()
    _triajes(ficha)
    st.divider()
    st.markdown("**Historial de wearable**")
    _graficas(ficha["id"])
    st.divider()
    _borrado(ficha)
