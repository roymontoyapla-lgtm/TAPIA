# -*- coding: utf-8 -*-
"""
Pagina principal de triaje con soporte multi-wearable e historial acumulativo.
"""

from __future__ import annotations

import os
import tempfile
from datetime import datetime
from typing import Any, Dict, List, Optional

import streamlit as st

from ...ai.gpt_client import get_ai_urgency
from ...core.config import cfg
from ...core.models import PatientInfo, Questionnaire
from ...core.report import build_report
from ...core.triage import URGENCY_LABELS, merge_buckets, triage_ap_vs_specialist, urgency_score_and_bucket
from ...core.wearable import filter_by_days, summarize
from ...db import database as db
from ...export.pdf import REPORTLAB_OK, save_pdf
from ...wearables.detector import load_and_detect, ADAPTER_NAMES
from ...wearables.cloud import DropboxSource
from ...wearables.sync import sync_patient
from ...core.lab_analyzer import extract_lab_values, lab_urgency_score
from ...core.anthropometry import obesity_urgency_score
from ...core.lifestyle import build_lifestyle_plan, render_plan_text
from ...db.database import save_lab_result, get_latest_lab
from ...wearables.adapter_apple_xml import AppleHealthXMLAdapter
from ...compliance.audit import init_audit_table, log, Action
from ..session import (TriageRecord, get_patient, init, save_triage,
                        set_patient, set_wearable_records)
from ..theme import URGENCIA, urgency_badge_html

_BUCKET_COLOR = URGENCIA


def _urgency_badge(bucket: str) -> None:
    label = URGENCY_LABELS.get(bucket, bucket)
    st.markdown(urgency_badge_html(label, bucket), unsafe_allow_html=True)


def _paciente_preseleccionado() -> dict:
    """
    Datos del paciente que venia marcado desde la pagina de Pacientes, para
    no tener que volver a escribir su nombre. Vacio si no hay ninguno.
    """
    pid = get_patient()
    if pid is None:
        return {}
    for p in db.list_patients():
        if p.get("id") == pid:
            return p
    return {}


def _aviso_paciente_en_curso(previo: dict) -> None:
    """
    Va FUERA del formulario: st.button no se puede usar dentro de un
    st.form (solo form_submit_button), y meterlo ahi rompe la pagina.
    """
    if not previo:
        return
    c_aviso, c_boton = st.columns([3, 1])
    c_aviso.caption(f"Continuando con **{previo['name']}**, que venias de Pacientes.")
    if c_boton.button("Otro paciente", use_container_width=True):
        set_patient(None)
        st.rerun()


SEXOS = ["M", "F", "Otro"]


def _paso_paciente(datos: dict) -> Optional[str]:
    """Paso 1. Devuelve el motivo por el que no se puede avanzar, o None."""
    guardado = datos.setdefault("paciente", {})

    c1, c2, c3 = st.columns([3, 1, 1])
    nombre = c1.text_input(
        "Nombre completo", value=guardado.get("name", ""),
        placeholder="Ej. Maria Lopez Garcia", key="tp_nombre",
    )
    edad = c2.number_input(
        "Edad", min_value=1, max_value=129,
        value=int(guardado.get("age") or 45), step=1, key="tp_edad",
    )
    sexo = c3.selectbox(
        "Sexo", SEXOS,
        index=SEXOS.index(guardado["sex"]) if guardado.get("sex") in SEXOS else 0,
        key="tp_sexo",
    )

    guardado.update({"name": nombre.strip(), "age": int(edad), "sex": sexo})
    if not guardado["name"]:
        return "Escribe el nombre del paciente para continuar."
    return None


def _paso_cuestionario(datos: dict) -> Optional[str]:
    """Paso 3. Sin validacion: todas las respuestas tienen valor por defecto."""
    g = datos.setdefault("cuestionario", {})

    c1, c2 = st.columns(2)
    with c1:
        g["fever"] = st.checkbox(
            "Fiebre actual", value=bool(g.get("fever")), key="tq_fiebre")
        g["headache"] = st.checkbox(
            "Dolor de cabeza en el último mes",
            value=bool(g.get("headache")), key="tq_cabeza")
    with c2:
        g["general"] = st.slider(
            "Estado general percibido", 1, 5, int(g.get("general", 3)),
            help="1=muy mal | 5=excelente", key="tq_general")
        g["rest"] = st.slider(
            "Calidad del descanso", 1, 5, int(g.get("rest", 3)),
            help="1=muy mal | 5=excelente", key="tq_descanso")
    c3, c4 = st.columns(2)
    with c3:
        g["exdays"] = st.number_input(
            "Días de ejercicio (últimas semanas)", min_value=0, max_value=60,
            value=int(g.get("exdays", 3)), key="tq_ejercicio")
    with c4:
        g["diet"] = st.text_input(
            "Estilo de alimentación", value=g.get("diet", ""),
            placeholder="mediterránea, vegetariana...", key="tq_dieta")
    g["chronic"] = st.text_input(
        "Enfermedades crónicas o preexistentes", value=g.get("chronic", ""),
        placeholder="Diabetes, hipertensión... (vacío si ninguna)", key="tq_cronicas")
    return None


def _patient_info(datos: dict) -> PatientInfo:
    g = datos.get("paciente", {})
    return PatientInfo(name=g.get("name", ""), age=int(g.get("age") or 45),
                       sex=g.get("sex", "M"))


def _questionnaire(datos: dict) -> Questionnaire:
    g = datos.get("cuestionario", {})
    return Questionnaire(
        headache_last_month=bool(g.get("headache")), fever=bool(g.get("fever")),
        general_feeling=int(g.get("general", 3)),
        diet_style=str(g.get("diet", "")).strip(),
        rested_enough=int(g.get("rest", 3)),
        exercise_days_last_weeks=int(g.get("exdays", 3)),
        other_notes=str(g.get("chronic", "")).strip(),
    )


def _paso_medidas(datos: dict) -> Optional[str]:
    """
    Paso 4: antropometria y analiticas. Todo opcional, y se dice.
    """
    g = datos.setdefault("medidas", {})

    st.markdown("**Antropometría**")
    st.caption("Permite calcular el IMC y el riesgo cardiovascular por obesidad abdominal.")
    c1, c2, c3 = st.columns(3)
    with c1:
        peso = st.number_input(
            "Peso (kg)", min_value=0.0, max_value=400.0,
            value=float(g.get("weight_kg") or 0.0), step=0.5,
            help="Dejar en 0 si no se quiere indicar.", key="tm_peso")
    with c2:
        altura = st.number_input(
            "Altura (cm)", min_value=0.0, max_value=250.0,
            value=float(g.get("height_cm") or 0.0), step=1.0,
            help="Dejar en 0 si no se quiere indicar.", key="tm_altura")
    with c3:
        cintura = st.number_input(
            "Circunferencia abdominal (cm)", min_value=0.0, max_value=250.0,
            value=float(g.get("waist_cm") or 0.0), step=1.0,
            help="Medida a la altura del ombligo. Dejar en 0 si no se quiere indicar.",
            key="tm_cintura")

    g["weight_kg"] = peso    if peso    > 0 else None
    g["height_cm"] = altura  if altura  > 0 else None
    g["waist_cm"]  = cintura if cintura > 0 else None

    st.divider()
    st.markdown("**Análisis clínicos**")
    st.caption(
        "Sube una o varias fotos de tu análisis de sangre u orina "
        "(si el informe tiene varias páginas, sube cada página en orden)."
    )
    imagenes = st.file_uploader(
        "Imágenes del análisis (JPG, PNG) - puedes seleccionar varias",
        type=["jpg", "jpeg", "png"],
        key="lab_image_upload",
        accept_multiple_files=True,
    )
    if imagenes:
        st.caption(f"{len(imagenes)} página(s) seleccionada(s): "
                   + ", ".join(f.name for f in imagenes))
    return None


def _anthro_input(datos: dict) -> dict:
    g = datos.get("medidas", {})
    return {"weight_kg": g.get("weight_kg"),
            "height_cm": g.get("height_cm"),
            "waist_cm":  g.get("waist_cm")}


def _section_cloud_sync(patient, patient_id) -> None:
    """
    Carga bajo demanda desde la nube, junto a la subida manual de fichero.

    Apple Health no tiene API: la app del movil (Health Auto Export) deja los
    JSON en una carpeta de Dropbox y aqui se leen cuando hace falta.
    """
    patient_name = (getattr(patient, "name", "") or "").strip()

    source = DropboxSource(
        folder=cfg.wearable_sync.folder,
        extensions=tuple(cfg.wearable_sync.extensions),
    )

    st.markdown("**O carga los datos guardados en la nube**")

    if not source.is_configured():
        with st.expander("Carga automática desde Dropbox (sin configurar)"):
            faltan = ", ".join(source.missing_config()) or "las credenciales de Dropbox"
            st.caption(
                f"Falta definir {faltan} en el fichero .env. Con eso, la app "
                "Health Auto Export del iPhone deja los JSON en una carpeta de "
                "Dropbox y TAPIA los carga con un botón, sin subir ficheros a mano."
            )
            st.markdown(
                "1. Crea una app en dropbox.com/developers (acceso *App folder*, "
                "permisos `files.metadata.read` y `files.content.read`).\n"
                "2. Genera un token de refresco y ponlo en `.env`.\n"
                "3. En Health Auto Export, crea una automatizacion que exporte "
                "a esa carpeta en formato JSON con agregacion diaria."
            )
        return

    estado = None
    if patient_id:
        try:
            estado = db.get_sync_state(patient_id, source.NAME)
        except Exception:
            estado = None

    col_btn, col_info = st.columns([2, 3])
    with col_btn:
        pulsado = st.button(
            "Cargar desde Dropbox",
            use_container_width=True,
            disabled=not patient_name,
            help=("Descarga los ficheros nuevos que haya dejado el movil. "
                  "Solo se importan los días que falten."),
        )
        releer = st.checkbox(
            "Releer todo el historial", value=False,
            help="Vuelve a procesar todos los ficheros, no solo los nuevos.",
        )
    with col_info:
        if not patient_name:
            st.caption("Escribe el nombre del paciente para poder cargar sus datos.")
        elif estado and estado.get("last_sync_at"):
            st.caption(
                f"Última sincronización: {estado['last_sync_at'][:16].replace('T', ' ')}"
                + (f" | último fichero: {estado['last_file']}" if estado.get("last_file") else "")
            )
        else:
            st.caption("Este paciente no se ha sincronizado todavía con Dropbox.")

    if not pulsado:
        return

    if not patient_name:
        st.warning("Indica primero el nombre del paciente.")
        return

    try:
        pid = patient_id or db.get_or_create_patient(patient_name, patient.age, patient.sex)
    except Exception as e:
        st.error(f"No se pudo identificar al paciente: {e}")
        return

    with st.spinner("Descargando datos desde Dropbox..."):
        resultado = sync_patient(
            pid, source=source, full=releer, max_files=cfg.wearable_sync.max_files,
        )

    for error in resultado.errors:
        st.warning(error)

    if resultado.days_inserted:
        st.success(resultado.summary())
        log(
            Action.WEARABLE_IMPORT,
            patient_id=pid,
            source=source.NAME,
            details=(f"ficheros={resultado.files_imported};"
                     f"dias_nuevos={resultado.days_inserted};"
                     f"formatos={','.join(resultado.adapters) or 'N/D'}"),
        )
        st.rerun()
    elif not resultado.errors:
        st.info(resultado.summary())


def _section_wearable(patient):
    """
    Sube el JSON, lo importa en la BD de forma incremental,
    y devuelve los registros historicos acumulados para el analisis.
    `patient` es un PatientInfo con name, age y sex ya rellenados en el formulario.
    """
    patient_name = patient.name

    with st.expander("Formatos soportados"):
        for name, desc in ADAPTER_NAMES.items():
            st.markdown(f"- **{desc}** (`{name}`)")

    # Selector de dias solo relevante para XML/ZIP de Apple Health
    col_days, _ = st.columns([2, 3])
    xml_days = col_days.number_input(
        "Días a importar (solo para Apple Health)",
        min_value=30, max_value=730, value=180, step=30,
        help="Cuantos días de historial extraer. Para JSON se usan todos los datos.",
    )
    st.session_state["xml_days"] = xml_days

    st.info(
        "💡 **Consejo de velocidad:** si usas Apple Health, sube directamente el "
        "**ZIP** que exporta el iPhone sin descomprimirlo. Es hasta 10 veces más "
        "rápido de subir que el XML suelto y TAPIA lo lee igual de bien."
    )

    uploaded = st.file_uploader(
        "Sube el fichero JSON, el ZIP o el XML de Apple Health",
        type=["json", "xml", "zip"],
        help="TAPIA guarda los datos de forma acumulativa. Solo se importan los días nuevos.",
    )

    # Si hay paciente con historial previo, mostrarlo
    patient_id = None
    if patient_name:
        try:
            # Buscar si ya existe el paciente en BD
            patients = db.list_patients()
            for p in patients:
                if p["name"].lower() == patient_name.lower():
                    patient_id = p["id"]
                    break

            if patient_id:
                stats = db.get_wearable_stats(patient_id)
                if stats["total_days"] > 0:
                    st.info(
                        f"Historial existente: **{stats['total_days']} días** "
                        f"({stats['first_date']} a {stats['last_date']}) | "
                        f"Última importación: {stats['last_import'][:10]}"
                    )
        except Exception:
            pass

    _section_cloud_sync(patient, patient_id)

    if uploaded is None:
        # Si no sube fichero pero hay historial, usar el historial
        if patient_id:
            history = db.get_wearable_history(patient_id)
            if history:
                set_wearable_records(history)
                w30 = summarize(filter_by_days(history, cfg.wearable.window_short))
                w56 = summarize(filter_by_days(history, cfg.wearable.window_long))
                st.caption(f"Usando historial guardado: {len(history)} días totales")
                with st.expander("Vista previa wearable (último mes)", expanded=True):
                    _preview_wearable(w30)
                return history, w30, w56, None, patient_id
        return None, None, None, None, patient_id

    try:
        raw_bytes = uploaded.read()
        # Detectar si es XML o ZIP de Apple Health
        xml_adapter  = AppleHealthXMLAdapter()
        is_apple_hf  = uploaded.name.lower().endswith((".xml", ".zip")) and xml_adapter.can_handle(raw_bytes)

        if is_apple_hf:
            origen = "ZIP" if raw_bytes[:2] == b"PK" else "XML"
            with st.spinner(f"Procesando {origen} de Apple Health... (puede tardar unos minutos)"):
                days_xml = st.session_state.get("xml_days", 180)
                records_norm = xml_adapter.normalize(raw_bytes, days=days_xml)
            from ...wearables.detector import to_tapia_dicts
            new_records  = to_tapia_dicts(records_norm)
            adapter_name = xml_adapter.NAME
        else:
            new_records, adapter_name = load_and_detect(raw_bytes)

        if not new_records:
            # El XML de Apple sabe explicar por que salio vacio (ventana de
            # fechas, o tipos que no usamos); el mensaje generico no ayuda.
            motivo = xml_adapter.explain_empty() if is_apple_hf else ""
            st.error(motivo or "El fichero no contiene registros validos.")
            return None, None, None, None, patient_id

        # Importacion incremental en BD
        if patient_name:
            try:
                pid = db.get_or_create_patient(patient_name, patient.age, patient.sex)
                result = db.import_wearable_records(pid, new_records, source=adapter_name)
                patient_id = pid

                if result["inserted"] > 0 and result["skipped"] > 0:
                    st.success(
                        f"Formato: **{ADAPTER_NAMES.get(adapter_name, adapter_name)}** | "
                        f"Nuevos días importados: **{result['inserted']}** | "
                        f"Ya existian: **{result['skipped']}**"
                    )
                elif result["inserted"] > 0:
                    st.success(
                        f"Formato: **{ADAPTER_NAMES.get(adapter_name, adapter_name)}** | "
                        f"**{result['inserted']}** días importados correctamente"
                    )
                else:
                    st.info("Todos los días de este fichero ya estaban guardados. No hay datos nuevos.")

            except Exception as e:
                st.warning(f"No se pudo guardar en BD: {e}. Se usa solo el fichero subido.")
                patient_id = None

        # Combinar fichero nuevo con historial existente para el analisis
        if patient_id:
            all_records = db.get_wearable_history(patient_id)
        else:
            all_records = new_records

        set_wearable_records(all_records)
        w30 = summarize(filter_by_days(all_records, cfg.wearable.window_short))
        w56 = summarize(filter_by_days(all_records, cfg.wearable.window_long))

        with st.expander("Vista previa wearable (último mes)", expanded=True):
            _preview_wearable(w30)

        return all_records, w30, w56, adapter_name, patient_id

    except ValueError as e:
        st.error(str(e))
        return None, None, None, None, patient_id
    except Exception as e:
        st.error(f"Error al leer el fichero: {e}")
        return None, None, None, None, patient_id


def _paso_wearable(datos: dict) -> Optional[str]:
    """
    Paso 2. Deja en `datos` lo que necesita el calculo y devuelve el motivo
    por el que no se puede avanzar, o None.
    """
    registros, w30, w56, adaptador, patient_id = _section_wearable(_patient_info(datos))

    datos["wearable"] = {
        "registros":  registros,
        "w30":        w30,
        "w56":        w56,
        "adaptador":  adaptador,
        "patient_id": patient_id,
    }
    if patient_id:
        paciente = _patient_info(datos)
        db.update_patient_info(patient_id, paciente.age, paciente.sex)

    if registros is None or w30 is None:
        return ("Sin datos del wearable no se puede puntuar el triaje. "
                "Sube un fichero, cárgalo desde Dropbox, o elige un paciente "
                "que ya tenga historial guardado.")
    return None


def _preview_wearable(w) -> None:
    def _v(val, unit=""): return f"{val}{unit}" if val is not None else "N/D"
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("FC reposo media",  _v(w.avg_resting_hr, " bpm"))
    c2.metric("Pasos medios/día", _v(w.avg_steps))
    c3.metric("Sueño medio",      _v(w.avg_sleep_h, " h"))
    c4.metric("Ejercicio medio",  _v(w.avg_exercise_min, " min"))
    st.caption(
        f"{w.days} días | {w.range} | "
        f"Sueño <6h: {w.low_sleep_days} | "
        f"<3000 pasos: {w.very_low_activity_days} | "
        f"FC >=90: {w.high_resting_hr_days}"
    )


def _lifestyle_tab(plan) -> None:
    """Resumen del plan de alimentacion y ejercicio dentro del triaje."""
    if plan is None:
        st.info("No se ha podido calcular el plan con los datos disponibles.")
        return

    n, e = plan.nutrition, plan.exercise
    en   = n.energy

    if plan.medical_clearance:
        st.error(
            "Requiere autorización médica antes de iniciar el programa de ejercicio. "
            "Hasta entonces, solo actividad ligera."
        )

    c1, c2, c3 = st.columns(3)
    c1.metric("Ingesta objetivo",
              f"{en.target_kcal} kcal/día" if en.target_kcal else "N/D",
              en.objective_label, delta_color="off")
    c2.metric("Ejercicio objetivo", f"{e.weekly_min_target} min/sem",
              f"inicio: {e.weekly_min_start} min/sem", delta_color="off")
    c3.metric("Pasos objetivo", f"{e.steps_goal}/día",
              f"actual: {e.baseline_steps}" if e.baseline_steps is not None else "sin wearable",
              delta_color="off")

    cA, cB = st.columns(2)
    with cA:
        st.markdown("**Alimentación**")
        st.caption(n.pattern)
        for p in n.priorities[:4]:
            st.markdown(f"- {p}")
    with cB:
        st.markdown("**Ejercicio**")
        st.caption(f"Intensidad: {e.intensity}")
        for p in e.progression[:4]:
            st.markdown(f"- {p}")

    if plan.cautions:
        st.markdown("**Avisos de seguridad**")
        for c in plan.cautions:
            st.warning(c)

    st.markdown("**Objetivos**")
    for g in plan.goals[:6]:
        st.markdown(f"- {g}")

    st.caption(
        "Plan orientativo según las directrices de la OMS. "
        "En la página 'Alimentación y ejercicio' puede ampliarse, redactarse con IA y descargarse."
    )
    with st.expander("Ver el plan completo"):
        st.code(render_plan_text(plan), language=None)


def _section_result(patient, q, w30, w56, rec, spec, reasons,
                    local_bucket, local_score, local_motivos,
                    ai, final_bucket, report,
                    lab_data=None, lab_score=0,
                    anthro_data=None, obesity_score=0,
                    lifestyle_plan=None) -> None:
    st.divider()
    st.subheader("Resultado del triaje")
    _urgency_badge(final_bucket)

    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown("**AP vs Especialista**")
        st.info(f"**{rec}**")
        if spec != "-":
            st.warning(f"Especialidad sugerida: {spec}")
    with c2:
        st.markdown("**Prioridad IA**")
        ai_bucket = ai.get("urgency", "2_semanas")
        col   = _BUCKET_COLOR.get(ai_bucket, "#555")
        label = URGENCY_LABELS.get(ai_bucket, ai_bucket)
        st.markdown(f"<span style='color:{col};font-weight:bold;'>{label}</span>",
                    unsafe_allow_html=True)
        if ai.get("_model_used"):
            st.caption(f"Modelo: {ai['_model_used']}")
    with c3:
        st.markdown("**Score local**")
        st.metric("Puntuación", local_score,
                  delta=URGENCY_LABELS[local_bucket], delta_color="off")

    tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs([
        "Motivos de score", "Justificación IA", "Análisis clínico",
        "Antropometría", "Alimentación y ejercicio", "Informe completo",
    ])
    with tab1:
        st.markdown("**Factores del score:**")
        for m in local_motivos: st.markdown(f"- {m}")
        st.markdown("**Motivos AP vs especialista:**")
        for r in reasons[:6]: st.markdown(f"- {r}")
    with tab2:
        if ai.get("justification"):
            st.markdown(ai["justification"])
        if ai.get("red_flags"):
            st.error("**Banderas rojas detectadas:**")
            for rf in ai["red_flags"]: st.markdown(f"- {rf}")
        if not ai.get("justification") and not ai.get("red_flags"):
            st.info("La IA no genero justificacion adicional.")
    with tab3:
        if lab_data and lab_data.get("_success"):
            col1, col2, col3 = st.columns(3)
            with col1:
                st.markdown("**Hemograma**")
                hema = lab_data.get("hemograma", {})
                for k, v in hema.items():
                    if v is not None:
                        st.markdown(f"- {k.replace('_',' ')}: **{v}**")
            with col2:
                st.markdown("**Bioquimica**")
                bio = lab_data.get("bioquimica", {})
                for k, v in bio.items():
                    if v is not None:
                        st.markdown(f"- {k.replace('_',' ')}: **{v}**")
            with col3:
                st.markdown("**Orina**")
                ori = lab_data.get("orina", {})
                for k, v in ori.items():
                    if v is not None:
                        st.markdown(f"- {k.replace('_',' ')}: **{v}**")
            if lab_data.get("valores_fuera_rango"):
                st.error("**Valores fuera de rango:**")
                for v in lab_data["valores_fuera_rango"]:
                    st.markdown(f"- {v}")
            if lab_score > 0:
                st.warning(f"Score adicional por análisis: **+{lab_score}**")
        else:
            st.info("No se subio ningun análisis clínico en este triaje.")

    with tab4:
        if anthro_data and (anthro_data.get("weight_kg") or anthro_data.get("height_cm") or anthro_data.get("waist_cm")):
            c1, c2, c3 = st.columns(3)
            c1.metric("Peso",   f"{anthro_data.get('weight_kg') or 'N/D'} kg")
            c2.metric("Altura", f"{anthro_data.get('height_cm') or 'N/D'} cm")
            c3.metric("Circunf. abdominal", f"{anthro_data.get('waist_cm') or 'N/D'} cm")

            c4, c5 = st.columns(2)
            with c4:
                st.markdown("**IMC (Índice de Masa Corporal)**")
                bmi = anthro_data.get("bmi")
                bmi_cat = anthro_data.get("bmi_category", "N/D")
                if bmi is not None:
                    st.metric("IMC", bmi, delta=bmi_cat, delta_color="off")
                else:
                    st.info("Introduce peso y altura para calcular el IMC.")
            with c5:
                st.markdown("**Riesgo cardiovascular (circunf. abdominal)**")
                waist_cat = anthro_data.get("waist_category", "N/D")
                if anthro_data.get("waist_cm") is not None:
                    color = "#c0392b" if "muy" in waist_cat else ("#e67e22" if "aumentado" in waist_cat else "#27ae60")
                    st.markdown(f"<span style='color:{color};font-weight:bold;'>{waist_cat}</span>",
                               unsafe_allow_html=True)
                else:
                    st.info("Introduce la circunferencia abdominal para calcular el riesgo.")

            if obesity_score > 0:
                st.warning(f"Score adicional por antropometría: **+{obesity_score}**")
        else:
            st.info("No se introdujeron datos antropometricos en este triaje.")

    with tab5:
        _lifestyle_tab(lifestyle_plan)

    with tab6:
        st.code(report, language=None)

    st.divider()
    _download_buttons(report, patient, final_bucket, local_score, local_bucket,
                      ai.get("urgency","2_semanas"), ai.get("justification",""),
                      ai.get("red_flags",[]), w30, reasons, local_motivos)


def _download_buttons(report, patient, final_bucket, local_score, local_bucket,
                      ai_bucket, ai_just, ai_flags, w30, reasons, motivos) -> None:
    c1, c2 = st.columns(2)
    fname = f"tapia_{patient.name.replace(' ','_')}_{datetime.now().strftime('%Y%m%d_%H%M')}"
    with c1:
        st.download_button(
            "Descargar informe (.txt)",
            data=report.encode("utf-8"),
            file_name=f"{fname}.txt",
            mime="text/plain",
        )
    with c2:
        if REPORTLAB_OK:
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                tmp_path = tmp.name
            try:
                w30_data = {
                    "avg_resting_hr":         w30.avg_resting_hr,
                    "avg_steps":              w30.avg_steps,
                    "avg_sleep_h":            w30.avg_sleep_h,
                    "avg_exercise_min":       w30.avg_exercise_min,
                    "low_sleep_days":         w30.low_sleep_days,
                    "very_low_activity_days": w30.very_low_activity_days,
                    "high_resting_hr_days":   w30.high_resting_hr_days,
                }
                save_pdf(
                    tmp_path, report,
                    patient_name=patient.name, patient_age=patient.age, patient_sex=patient.sex,
                    final_bucket=final_bucket, local_score=local_score, local_bucket=local_bucket,
                    ai_bucket=ai_bucket, ai_justification=ai_just, ai_red_flags=ai_flags,
                    w30_data=w30_data, reasons=reasons, local_motivos=motivos,
                )
                with open(tmp_path, "rb") as f:
                    pdf_bytes = f.read()
                st.download_button(
                    "Descargar informe (.pdf)",
                    data=pdf_bytes,
                    file_name=f"{fname}.pdf",
                    mime="application/pdf",
                )
            except Exception as e:
                st.warning(f"No se pudo generar el PDF: {e}")
            finally:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
        else:
            st.info("Instala reportlab para habilitar la descarga en PDF.")


# ---------------------------------------------------------------------------
# Asistente por pasos
#
# Antes era un unico formulario con cuatro bloques, la subida del wearable
# DEBAJO del boton de enviar y ninguna pista de cuanto quedaba ni de que era
# obligatorio. Ahora cada paso pide una cosa, dice si es opcional y no deja
# seguir sin lo imprescindible.
# ---------------------------------------------------------------------------

PASO      = "triaje_paso"
ALCANZADO = "triaje_alcanzado"
DATOS     = "triaje_datos"
RESULTADO = "triaje_resultado"

PASOS = [
    ("Paciente",     "Nombre, edad y sexo",                 _paso_paciente),
    ("Wearable",     "De dónde salen los datos de actividad", _paso_wearable),
    ("Cuestionario", "Síntomas y hábitos",                _paso_cuestionario),
    ("Medidas",      "Antropometría y análisis (opcional)", _paso_medidas),
]


def _datos() -> dict:
    return st.session_state.setdefault(DATOS, {})


def _ir_al_paso(n: int) -> None:
    st.session_state[PASO] = n
    st.session_state[ALCANZADO] = max(st.session_state.get(ALCANZADO, 0), n)
    st.rerun()


def _reiniciar_asistente() -> None:
    """Empieza un triaje nuevo sin arrastrar respuestas del anterior."""
    for clave in (PASO, ALCANZADO, DATOS, RESULTADO):
        st.session_state.pop(clave, None)
    for clave in [k for k in list(st.session_state)
                  if k.startswith(("tp_", "tq_", "tm_"))]:
        st.session_state.pop(clave, None)
    st.session_state.pop("lab_image_upload", None)


def _sincronizar_con_paciente_en_curso(datos: dict) -> None:
    """
    Si se llega desde Pacientes con otro paciente, se rellena el paso 1 con
    sus datos. Sin esto, el nombre precargado se quedaba pegado al anterior.
    """
    previo = _paciente_preseleccionado()
    if not previo:
        return
    guardado = datos.get("paciente") or {}
    if guardado.get("id") == previo["id"]:
        return
    datos["paciente"] = {
        "id":   previo["id"],
        "name": previo.get("name", ""),
        "age":  int(previo.get("age") or 45),
        "sex":  previo.get("sex") if previo.get("sex") in SEXOS else "M",
    }
    for clave in ("tp_nombre", "tp_edad", "tp_sexo"):
        st.session_state.pop(clave, None)


def _barra_pasos(actual: int, alcanzado: int) -> None:
    """
    Donde estoy y cuanto queda. Los pasos ya visitados son clicables: volver
    a cambiar una respuesta no obliga a rehacer el camino.
    """
    # Contenedor horizontal con salto de linea en vez de columnas: en el
    # movil cuatro columnas se apilan y la cabecera se come media pantalla.
    with st.container(key="barra_pasos", horizontal=True, wrap=True):
        for i, (nombre, _, _) in enumerate(PASOS):
            marca = "✓ " if i < alcanzado and i != actual else ""
            if st.button(f"{marca}{i + 1}. {nombre}",
                         key=f"ir_paso_{i}",
                         type="primary" if i == actual else "secondary",
                         disabled=i > alcanzado):
                _ir_al_paso(i)
    st.caption(f"Paso {actual + 1} de {len(PASOS)}")


def _navegacion(actual: int, error: Optional[str]) -> None:
    """Atras / Siguiente, o el boton de ejecutar en el ultimo paso."""
    st.divider()
    ultimo = actual == len(PASOS) - 1
    c1, c2 = st.columns([1, 2])

    if actual > 0 and c1.button("Atrás", use_container_width=True):
        _ir_al_paso(actual - 1)

    etiqueta = "Ejecutar triaje" if ultimo else "Siguiente"
    if c2.button(etiqueta, type="primary", use_container_width=True,
                 key=f"siguiente_{actual}"):
        if error:
            st.error(error)
            return
        if ultimo:
            _ejecutar_y_guardar(_datos())
            st.rerun()
        else:
            _ir_al_paso(actual + 1)


def _ejecutar_y_guardar(datos: dict) -> None:
    """
    Calcula el triaje y guarda el resultado en la sesion.

    Guardarlo importa: antes el resultado solo existia en la pasada en la que
    se pulsaba 'Ejecutar', asi que al pulsar cualquier descarga la pagina se
    redibujaba y el informe desaparecia de la pantalla.
    """
    try:
        st.session_state[RESULTADO] = _calcular_triaje(datos)
    except Exception as e:
        st.session_state[RESULTADO] = {"error": str(e)}


def run() -> None:
    init()
    db.init_db()

    st.title("Triaje de paciente")

    # Resultado: ocupa la pantalla entera hasta que se pida otro triaje.
    resultado = st.session_state.get(RESULTADO)
    if resultado:
        if resultado.get("error"):
            st.error(f"Error durante el triaje: {resultado['error']}")
            if st.button("Volver al formulario"):
                st.session_state.pop(RESULTADO, None)
                st.rerun()
            return
        if st.button("Nuevo triaje"):
            _reiniciar_asistente()
            st.rerun()
        _section_result(**resultado["args"])
        return

    st.caption(
        "Cuatro pasos. Solo el paciente y los datos del wearable son "
        "obligatorios; lo demás afina la prioridad."
    )

    datos = _datos()
    _sincronizar_con_paciente_en_curso(datos)
    _aviso_paciente_en_curso(_paciente_preseleccionado())

    actual = int(st.session_state.get(PASO, 0))
    actual = min(max(actual, 0), len(PASOS) - 1)
    alcanzado = max(int(st.session_state.get(ALCANZADO, 0)), actual)

    _barra_pasos(actual, alcanzado)

    nombre, explicacion, pintar = PASOS[actual]
    st.subheader(nombre)
    st.caption(explicacion)
    error = pintar(datos)
    _navegacion(actual, error)


# Umbrales de escalado por score combinado (local + analitica + obesidad).
# La estrategia es deliberadamente conservadora: solo sube la prioridad,
# nunca la baja. No la relajes sin que lo pidan.
ESCALA_URGENTE = 9
ESCALA_7_DIAS  = 5


def _escalar_por_score(bucket: str, combined_score: int) -> str:
    """Sube la prioridad si el score combinado es alto. Nunca la baja."""
    if combined_score >= ESCALA_URGENTE and bucket != "urgente":
        return "urgente"
    if combined_score >= ESCALA_7_DIAS and bucket == "2_semanas":
        return "7_dias"
    return bucket


def _calcular_triaje(datos: dict) -> dict:
    """
    Todo el calculo, separado de la interfaz. Devuelve los argumentos con los
    que se dibuja el resultado, para poder volver a pintarlo sin recalcular.
    """
    patient   = _patient_info(datos)
    q         = _questionnaire(datos)
    anthro_input = _anthro_input(datos)
    wearable  = datos.get("wearable", {})
    w30, w56  = wearable.get("w30"), wearable.get("w56")
    patient_id = wearable.get("patient_id")

    with st.spinner("Ejecutando triaje y consultando IA..."):
        rec, spec, reasons = triage_ap_vs_specialist(q, w30, w56)
        local_bucket, local_score, local_motivos = urgency_score_and_bucket(
            patient, q, w30, w56)
        pre = build_report(
            patient, q, w30, w56, rec, spec, reasons,
            local_bucket, local_score, local_motivos,
            {"urgency": "2_semanas", "justification": "", "red_flags": []},
            local_bucket,
        )

        lab_data, lab_score, lab_motivos = _leer_analiticas(patient_id)

        obesity_score, obesity_motivos, bmi, bmi_cat, waist_cat = obesity_urgency_score(
            anthro_input.get("weight_kg"), anthro_input.get("height_cm"),
            anthro_input.get("waist_cm"), patient.sex,
        )
        anthro_data = {**anthro_input, "bmi": bmi,
                       "bmi_category": bmi_cat, "waist_category": waist_cat}
        if obesity_motivos:
            local_motivos.extend([f"[Antropometría] {m}" for m in obesity_motivos])

        ai = get_ai_urgency(pre, patient_name=patient.name)

        combined_score = local_score + lab_score + obesity_score
        if lab_motivos:
            local_motivos.extend([f"[Lab] {m}" for m in lab_motivos])

        final_bucket = _escalar_por_score(
            merge_buckets(local_bucket, ai.get("urgency", "2_semanas")),
            combined_score,
        )

        report = build_report(
            patient, q, w30, w56, rec, spec, reasons,
            local_bucket, local_score, local_motivos, ai, final_bucket,
            anthro=anthro_data,
        )

        if patient_id:
            db.save_anthropometry(
                patient_id=patient_id,
                weight_kg=anthro_data.get("weight_kg"),
                height_cm=anthro_data.get("height_cm"),
                waist_cm=anthro_data.get("waist_cm"),
                bmi=anthro_data.get("bmi"),
                bmi_category=anthro_data.get("bmi_category", ""),
                waist_category=anthro_data.get("waist_category", ""),
            )

        lifestyle_plan = _plan_de_vida(
            patient, q, anthro_data, w30, lab_data, final_bucket, patient_id)

        save_triage(TriageRecord(
            timestamp=datetime.now().strftime("%Y-%m-%d %H:%M"),
            patient_name=patient.name, patient_age=patient.age,
            patient_sex=patient.sex, local_bucket=local_bucket,
            local_score=local_score, final_bucket=final_bucket,
            ai_bucket=ai.get("urgency", "2_semanas"),
            ai_model=ai.get("_model_used", "N/D"),
            rec=rec, spec=spec, report_text=report, wearable_days=w30.days,
        ))
        db.save_triage(
            patient_name=patient.name, patient_age=patient.age,
            patient_sex=patient.sex, local_bucket=local_bucket,
            local_score=local_score, final_bucket=final_bucket,
            ai_bucket=ai.get("urgency", "2_semanas"),
            ai_model=ai.get("_model_used", ""),
            rec=rec, spec=spec, wearable_days=w30.days, report_text=report,
            patient_id=patient_id,
        )
        # Deja el paciente en curso: el plan y el informe lo preseleccionan.
        set_patient(patient_id)

        log(
            Action.TRIAGE_RUN,
            patient_id=patient_id, final_bucket=final_bucket,
            local_score=local_score, ai_model=ai.get("_model_used", ""),
            details=f"dias_wearable={w30.days}",
        )

    return {"args": dict(
        patient=patient, q=q, w30=w30, w56=w56, rec=rec, spec=spec,
        reasons=reasons, local_bucket=local_bucket, local_score=local_score,
        local_motivos=local_motivos, ai=ai, final_bucket=final_bucket,
        report=report, lab_data=lab_data, lab_score=lab_score,
        anthro_data=anthro_data, obesity_score=obesity_score,
        lifestyle_plan=lifestyle_plan,
    )}


def _leer_analiticas(patient_id):
    """Fotos de analitica -> valores y puntos. Sin fotos, no hace nada."""
    imagenes = st.session_state.get("lab_image_upload")
    if not imagenes:
        return {}, 0, []

    n = len(imagenes)
    with st.spinner(f"Leyendo análisis clínico con IA ({n} página{'s' if n > 1 else ''})..."):
        payload = []
        for f in imagenes:
            mime = "image/jpeg" if f.name.lower().endswith((".jpg", ".jpeg")) else "image/png"
            payload.append((f.read(), mime))
        lab_data = extract_lab_values(payload)

    if not lab_data.get("_success"):
        st.warning(f"No se pudo leer el análisis: {lab_data.get('_error', '')}")
        return lab_data, 0, []

    lab_score, lab_motivos = lab_urgency_score(lab_data)
    if patient_id:
        import json as _json
        save_lab_result(
            patient_id=patient_id,
            raw_json=_json.dumps(lab_data, ensure_ascii=False),
            fecha=lab_data.get("fecha_analisis"),
            laboratorio=lab_data.get("laboratorio"),
            score_lab=lab_score,
        )
    hechas = lab_data.get("_pages_processed", n)
    st.success(
        f"Análisis leído correctamente ({hechas} página{'s' if hechas > 1 else ''}). "
        f"Valores fuera de rango: {len(lab_data.get('valores_fuera_rango', []))}"
    )
    return lab_data, lab_score, lab_motivos


def _plan_de_vida(patient, q, anthro_data, w30, lab_data, final_bucket, patient_id):
    """El plan no puede tumbar el triaje: si falla, se avisa y se sigue."""
    try:
        plan = build_lifestyle_plan(
            patient=patient, q=q, anthro=anthro_data, w30=w30,
            lab_data=lab_data or None, final_bucket=final_bucket,
        )
    except Exception as e:
        st.warning(f"No se pudo calcular el plan de alimentación y ejercicio: {e}")
        return None

    # Solo se archiva si hay antropometria: sin peso ni altura el plan es
    # generico y no aporta historico.
    hay_medidas = any(anthro_data.get(k)
                      for k in ("weight_kg", "height_cm", "waist_cm"))
    if patient_id and hay_medidas:
        db.save_lifestyle_plan(
            patient_id=patient_id,
            plan_text=render_plan_text(plan),
            objective=plan.nutrition.energy.objective,
            target_kcal=plan.nutrition.energy.target_kcal,
            weekly_min=plan.exercise.weekly_min_target,
            steps_goal=plan.exercise.steps_goal,
            clearance=plan.medical_clearance,
        )
    return plan
