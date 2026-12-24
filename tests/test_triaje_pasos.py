# -*- coding: utf-8 -*-
"""
El triaje por pasos.

Antes era un unico formulario con cuatro bloques seguidos, la subida del
wearable DEBAJO del boton de enviar, y ninguna pista de cuanto quedaba ni de
que era obligatorio. Ademas el resultado solo existia en la pasada en la que
se pulsaba 'Ejecutar': al pulsar cualquier descarga, la pagina se redibujaba
y el informe desaparecia de la pantalla.
"""

from __future__ import annotations

import datetime
from unittest.mock import MagicMock

import pytest

from tapia.db import database as db
from tapia.ui import session as ui_session
from tapia.ui.streamlit_pages import page_triage

from .fake_streamlit import FakeStreamlit, Rerun


@pytest.fixture
def pagina(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_DB_PATH", tmp_path / "test.db")
    db.init_db()
    st = FakeStreamlit()
    monkeypatch.setattr(page_triage, "st", st)
    monkeypatch.setattr(ui_session, "st", st, raising=False)
    monkeypatch.setattr(ui_session, "_ST_OK", True, raising=False)

    fuente = MagicMock()
    fuente.NAME = "dropbox"
    fuente.is_configured.return_value = False
    fuente.missing_config.return_value = ["DROPBOX_APP_KEY"]
    monkeypatch.setattr(page_triage, "DropboxSource", lambda **kw: fuente)
    return st


def _paciente_con_wearable(dias: int = 40) -> int:
    hoy = datetime.date.today()
    pid = db.get_or_create_patient("Maria Lopez Garcia", 58, "F")
    db.import_wearable_records(pid, [{
        "fecha": (hoy - datetime.timedelta(days=i)).isoformat(),
        "pasos": 6000, "pulso_reposo_bpm_media": 65,
        "sueno_asleep_horas": 7.0, "min_ejercicio": 25,
        "hrv_sdnn_ms_media": 45,
    } for i in range(dias)])
    return pid


# ---------------------------------------------------------------------------
# Estructura
# ---------------------------------------------------------------------------

class TestLosPasos:

    def test_hay_cuatro_pasos_con_nombre_y_explicacion(self):
        assert len(page_triage.PASOS) == 4
        for nombre, explicacion, pintar in page_triage.PASOS:
            assert nombre and explicacion and callable(pintar)

    def test_empieza_en_el_primero(self, pagina):
        page_triage.run()
        assert pagina.session_state.get(page_triage.PASO, 0) == 0

    def test_dice_en_que_paso_se_esta(self, pagina):
        page_triage.run()
        assert "Paso 1 de 4" in pagina.texto_completo()

    def test_el_wearable_va_antes_del_boton_de_ejecutar(self):
        """
        Era el peor defecto del formulario antiguo: la subida del fichero
        aparecia DEBAJO del boton de enviar.
        """
        nombres = [n for n, _, _ in page_triage.PASOS]
        assert nombres.index("Wearable") < len(page_triage.PASOS) - 1

    def test_el_paso_opcional_se_marca_como_tal(self):
        _, explicacion, _ = page_triage.PASOS[3]
        assert "opcional" in explicacion.lower()


# ---------------------------------------------------------------------------
# Validacion: no dejar seguir sin lo imprescindible
# ---------------------------------------------------------------------------

class TestValidacion:

    def test_sin_nombre_no_avanza(self, pagina):
        pagina.respuestas[("button", "Siguiente")] = True
        page_triage.run()
        assert pagina.session_state.get(page_triage.PASO, 0) == 0
        assert "nombre" in pagina.texto_completo().lower()

    def test_con_nombre_avanza(self, pagina):
        pagina.respuestas[("text_input", "Nombre completo")] = "Maria Lopez Garcia"
        pagina.respuestas[("button", "Siguiente")] = True
        with pytest.raises(Rerun):
            page_triage.run()
        assert pagina.session_state[page_triage.PASO] == 1

    def test_sin_wearable_no_se_llega_al_cuestionario(self, pagina):
        pagina.session_state[page_triage.PASO] = 1
        pagina.session_state[page_triage.DATOS] = {
            "paciente": {"name": "Nadie Sin Datos", "age": 40, "sex": "M"}}
        pagina.respuestas[("button", "Siguiente")] = True
        page_triage.run()
        assert pagina.session_state[page_triage.PASO] == 1
        assert "wearable" in pagina.texto_completo().lower()

    def test_con_historial_guardado_si_avanza(self, pagina):
        _paciente_con_wearable()
        pagina.session_state[page_triage.PASO] = 1
        pagina.session_state[page_triage.DATOS] = {
            "paciente": {"name": "Maria Lopez Garcia", "age": 58, "sex": "F"}}
        pagina.respuestas[("button", "Siguiente")] = True
        with pytest.raises(Rerun):
            page_triage.run()
        assert pagina.session_state[page_triage.PASO] == 2

    def test_el_cuestionario_no_bloquea(self, pagina):
        """Todas sus respuestas tienen valor por defecto."""
        assert page_triage._paso_cuestionario({}) is None

    def test_las_medidas_no_bloquean(self, pagina):
        assert page_triage._paso_medidas({}) is None


# ---------------------------------------------------------------------------
# Navegacion
# ---------------------------------------------------------------------------

class TestNavegacion:

    def test_atras_vuelve_al_paso_anterior(self, pagina):
        pagina.session_state[page_triage.PASO] = 2
        pagina.session_state[page_triage.ALCANZADO] = 2
        pagina.session_state[page_triage.DATOS] = {
            "paciente": {"name": "Maria Lopez Garcia", "age": 58, "sex": "F"}}
        pagina.respuestas[("button", "Atrás")] = True
        with pytest.raises(Rerun):
            page_triage.run()
        assert pagina.session_state[page_triage.PASO] == 1

    def test_en_el_primer_paso_no_hay_atras(self, pagina):
        page_triage.run()
        etiquetas = [w[1] for w in pagina.widgets if w[0] == "button"]
        assert "Atrás" not in etiquetas

    def test_el_ultimo_paso_ejecuta_en_vez_de_avanzar(self, pagina):
        pagina.session_state[page_triage.PASO] = 3
        pagina.session_state[page_triage.ALCANZADO] = 3
        page_triage.run()
        etiquetas = [w[1] for w in pagina.widgets if w[0] == "button"]
        assert "Ejecutar triaje" in etiquetas
        assert "Siguiente" not in etiquetas
        assert "Atrás" in etiquetas

    def test_se_puede_volver_a_un_paso_ya_visitado(self, pagina):
        pagina.session_state[page_triage.PASO] = 2
        pagina.session_state[page_triage.ALCANZADO] = 2
        pagina.session_state[page_triage.DATOS] = {
            "paciente": {"name": "Maria Lopez Garcia", "age": 58, "sex": "F"}}
        pagina.respuestas[("key", "ir_paso_0")] = True
        with pytest.raises(Rerun):
            page_triage.run()
        assert pagina.session_state[page_triage.PASO] == 0

    def test_las_respuestas_sobreviven_al_ir_y_volver(self, pagina):
        datos = {}
        pagina.respuestas[("text_input", "Nombre completo")] = "Maria Lopez Garcia"
        page_triage._paso_paciente(datos)
        pagina.respuestas[("slider", "Estado general percibido")] = 5
        page_triage._paso_cuestionario(datos)

        assert datos["paciente"]["name"] == "Maria Lopez Garcia"
        assert page_triage._questionnaire(datos).general_feeling == 5


# ---------------------------------------------------------------------------
# El resultado se queda en pantalla
# ---------------------------------------------------------------------------

class TestResultado:

    def _resultado_falso(self, pagina):
        pagina.session_state[page_triage.RESULTADO] = {
            "args": dict(
                patient=None, q=None, w30=None, w56=None, rec="", spec="",
                reasons=[], local_bucket="7_dias", local_score=4,
                local_motivos=[], ai={}, final_bucket="7_dias", report="X",
            )}

    def test_el_resultado_se_guarda_en_la_sesion(self, pagina, monkeypatch):
        """
        Esto es lo que arregla que el informe desapareciera al pulsar una
        descarga: ya no depende de la pasada en la que se pulso 'Ejecutar'.
        """
        monkeypatch.setattr(page_triage, "_calcular_triaje",
                            lambda datos: {"args": {"report": "X"}})
        page_triage._ejecutar_y_guardar({})
        assert pagina.session_state[page_triage.RESULTADO]["args"]["report"] == "X"

    def test_mientras_haya_resultado_no_se_dibuja_el_asistente(self, pagina, monkeypatch):
        pintado = []
        monkeypatch.setattr(page_triage, "_section_result",
                            lambda **kw: pintado.append(kw))
        self._resultado_falso(pagina)
        page_triage.run()
        assert pintado, "el resultado tiene que volver a pintarse"
        assert "Paso 1 de 4" not in pagina.texto_completo()

    def test_un_error_del_calculo_no_rompe_la_pagina(self, pagina, monkeypatch):
        def _explota(datos):
            raise ValueError("fallo de prueba")
        monkeypatch.setattr(page_triage, "_calcular_triaje", _explota)
        page_triage._ejecutar_y_guardar({})
        page_triage.run()
        assert "fallo de prueba" in pagina.texto_completo()

    def test_nuevo_triaje_limpia_las_respuestas(self, pagina, monkeypatch):
        monkeypatch.setattr(page_triage, "_section_result", lambda **kw: None)
        self._resultado_falso(pagina)
        pagina.session_state[page_triage.DATOS] = {"paciente": {"name": "X"}}
        pagina.session_state["tq_fiebre"] = True
        pagina.session_state[page_triage.PASO] = 3
        pagina.respuestas[("button", "Nuevo triaje")] = True

        with pytest.raises(Rerun):
            page_triage.run()

        for clave in (page_triage.DATOS, page_triage.RESULTADO,
                      page_triage.PASO, "tq_fiebre"):
            assert clave not in pagina.session_state


# ---------------------------------------------------------------------------
# La regla clinica no se toca
# ---------------------------------------------------------------------------

class TestEscaladoPorScore:
    """
    El score combinado (local + analitica + antropometria) puede subir la
    prioridad, nunca bajarla. Queda fijado aqui para que un refactor no la
    relaje sin querer.
    """

    @pytest.mark.parametrize("bucket,score,esperado", [
        ("2_semanas", 0,  "2_semanas"),
        ("2_semanas", 4,  "2_semanas"),
        ("2_semanas", 5,  "7_dias"),     # umbral de 7 dias
        ("2_semanas", 8,  "7_dias"),
        ("2_semanas", 9,  "urgente"),    # umbral de urgente
        ("7_dias",    4,  "7_dias"),
        ("7_dias",    5,  "7_dias"),     # ya esta por encima: no cambia
        ("7_dias",    9,  "urgente"),
        ("urgente",   0,  "urgente"),    # nunca baja
        ("urgente",   9,  "urgente"),
    ])
    def test_umbrales(self, bucket, score, esperado):
        assert page_triage._escalar_por_score(bucket, score) == esperado

    def test_nunca_rebaja_la_prioridad(self):
        orden = {"2_semanas": 0, "7_dias": 1, "urgente": 2}
        for bucket in orden:
            for score in range(0, 15):
                salida = page_triage._escalar_por_score(bucket, score)
                assert orden[salida] >= orden[bucket], (
                    f"{bucket} con score {score} bajo a {salida}"
                )
