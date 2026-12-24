# -*- coding: utf-8 -*-
"""
El triaje recibe el paciente que venia marcado desde Pacientes.

Dos fallos que solo aparecian al abrir la aplicacion y que estos tests
cubren:

1. El aviso "Continuando con X" llevaba un st.button dentro del st.form.
   Streamlit solo admite form_submit_button ahi dentro, asi que la pagina
   entera se caia nada mas llegar desde Pacientes.
2. Sin preseleccion, llegar al triaje obligaba a reescribir el nombre.
"""

from __future__ import annotations

import pytest

from tapia.db import database as db
from tapia.ui import session as ui_session
from tapia.ui.streamlit_pages import page_triage

from unittest.mock import MagicMock

from .fake_streamlit import BotonEnFormulario, FakeStreamlit, Rerun


def _sin_dropbox(monkeypatch):
    """Dropbox sin configurar: la seccion de nube se dibuja igual."""
    fuente = MagicMock()
    fuente.NAME = "dropbox"
    fuente.is_configured.return_value = False
    fuente.missing_config.return_value = ["DROPBOX_APP_KEY"]
    monkeypatch.setattr(page_triage, "DropboxSource", lambda **kw: fuente)


@pytest.fixture
def pagina(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_DB_PATH", tmp_path / "test.db")
    db.init_db()
    st = FakeStreamlit()
    monkeypatch.setattr(page_triage, "st", st)
    monkeypatch.setattr(ui_session, "st", st, raising=False)
    monkeypatch.setattr(ui_session, "_ST_OK", True, raising=False)
    return st


def _paciente() -> int:
    return db.get_or_create_patient("Ana Torres Vidal", 67, "F")


class TestPreseleccion:

    def test_sin_paciente_el_formulario_sale_vacio(self, pagina):
        datos = {}
        page_triage._sincronizar_con_paciente_en_curso(datos)
        assert datos == {}
        page_triage._paso_paciente(datos)
        info = page_triage._patient_info(datos)
        assert info.name == ""
        assert info.age == 45

    def test_con_paciente_se_rellenan_nombre_edad_y_sexo(self, pagina):
        pid = _paciente()
        pagina.session_state["paciente_id"] = pid

        datos = {}
        page_triage._sincronizar_con_paciente_en_curso(datos)
        assert datos["paciente"]["name"] == "Ana Torres Vidal"

        page_triage._paso_paciente(datos)
        info = page_triage._patient_info(datos)
        assert (info.name, info.age, info.sex) == ("Ana Torres Vidal", 67, "F")

    def test_un_paciente_borrado_no_rompe_nada(self, pagina):
        pagina.session_state["paciente_id"] = 9999
        datos = {}
        page_triage._sincronizar_con_paciente_en_curso(datos)
        assert datos == {}
        assert page_triage._patient_info(datos).name == ""

    def test_sin_nombre_no_se_puede_avanzar(self, pagina):
        datos = {}
        error = page_triage._paso_paciente(datos)
        assert error and "nombre" in error.lower()

    def test_con_nombre_se_puede_avanzar(self, pagina):
        datos = {}
        pagina.respuestas[("text_input", "Nombre completo")] = "Ana Torres Vidal"
        assert page_triage._paso_paciente(datos) is None

    def test_cambiar_de_paciente_rehace_el_paso_uno(self, pagina):
        """
        Sin esto, llegar desde Pacientes con otro paciente dejaba el nombre
        del anterior pegado en el formulario.
        """
        primero = db.get_or_create_patient("Primero Uno", 30, "M")
        segundo = db.get_or_create_patient("Segundo Dos", 50, "F")

        datos = {}
        pagina.session_state["paciente_id"] = primero
        page_triage._sincronizar_con_paciente_en_curso(datos)
        assert datos["paciente"]["name"] == "Primero Uno"

        pagina.session_state["paciente_id"] = segundo
        pagina.session_state["tp_nombre"] = "Primero Uno"   # resto del widget
        page_triage._sincronizar_con_paciente_en_curso(datos)
        assert datos["paciente"]["name"] == "Segundo Dos"
        assert "tp_nombre" not in pagina.session_state

    def test_otro_paciente_limpia_la_seleccion(self, pagina):
        pid = _paciente()
        pagina.session_state["paciente_id"] = pid
        pagina.respuestas[("button", "Otro paciente")] = True

        with pytest.raises(Rerun):
            page_triage._aviso_paciente_en_curso({"name": "Ana Torres Vidal"})
        assert pagina.session_state["paciente_id"] is None


class TestReglaDeFormularios:
    """
    El asistente ya no usa st.form, pero la regla sigue valiendo para
    cualquier pagina: un boton dentro de un formulario tumba la pagina.
    """

    def test_el_aviso_no_puede_estar_dentro_de_un_formulario(self, pagina):
        with pytest.raises(BotonEnFormulario):
            with pagina.form("cualquiera"):
                page_triage._aviso_paciente_en_curso({"name": "Ana Torres Vidal"})

    def test_el_doble_detecta_de_verdad_el_boton_en_formulario(self, pagina):
        with pytest.raises(BotonEnFormulario):
            with pagina.form("x"):
                pagina.button("cualquiera")


class TestLaPaginaEntera:
    """
    Los dos tests de arriba comprueban la regla. Este comprueba que run()
    la respeta de verdad: es el unico que habria cazado el fallo.
    """

    def test_run_con_un_paciente_preseleccionado(self, pagina, monkeypatch):
        pid = _paciente()
        pagina.session_state["paciente_id"] = pid
        pagina.session_state["role"] = "admin"
        _sin_dropbox(monkeypatch)

        try:
            page_triage.run()
        except Rerun:
            pass          # alguna seccion pidio redibujar: no es un fallo

    def test_run_sin_paciente_preseleccionado(self, pagina, monkeypatch):
        pagina.session_state["role"] = "admin"
        _sin_dropbox(monkeypatch)
        try:
            page_triage.run()
        except Rerun:
            pass
