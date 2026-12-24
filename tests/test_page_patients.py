# -*- coding: utf-8 -*-
"""
Tests de la pagina de Pacientes.

El motivo de que existan: con dos o mas pacientes con datos de wearable la
pagina se caia entera. Dibujaba las graficas de TODOS a la vez y cada una
creaba un st.selectbox("Ventana temporal") sin key, asi que Streamlit
rechazaba el segundo por ID duplicado. No lo veia nadie porque ningun test
ejecutaba el codigo de la pagina.
"""

from __future__ import annotations

import datetime

import pytest

from tapia.db import database as db
from tapia.ui.streamlit_pages import page_patients
from tapia.ui import session as ui_session

from .fake_streamlit import DuplicateId, FakeStreamlit, Rerun


# ---------------------------------------------------------------------------
# Datos de prueba
# ---------------------------------------------------------------------------

def _sembrar(cuantos: int = 3, con_triaje: bool = True) -> list:
    hoy = datetime.date.today()
    ids = []
    for i in range(cuantos):
        nombre = f"Paciente Prueba {i}"
        pid = db.get_or_create_patient(nombre, 40 + i, "F" if i % 2 else "M")
        db.import_wearable_records(pid, [{
            "fecha": (hoy - datetime.timedelta(days=d)).isoformat(),
            "pasos": 5000 + d,
            "pulso_reposo_bpm_media": 60 + (d % 10),
            "sueno_asleep_horas": 7.0,
            "min_ejercicio": 20,
        } for d in range(10)])
        if con_triaje:
            db.save_triage(
                patient_name=nombre, patient_age=40 + i, patient_sex="F",
                local_bucket="7_dias", local_score=4, final_bucket="7_dias",
                ai_bucket="7_dias", ai_model="test", rec="Atencion primaria",
                spec="No", wearable_days=10,
                report_text=f"INFORME {nombre}", patient_id=pid,
            )
        ids.append(pid)
    return ids


@pytest.fixture
def pagina(tmp_path, monkeypatch):
    """page_patients con una base limpia y un Streamlit de mentira."""
    monkeypatch.setattr(db, "_DB_PATH", tmp_path / "test.db")
    db.init_db()

    st = FakeStreamlit()
    monkeypatch.setattr(page_patients, "st", st)
    monkeypatch.setattr(ui_session, "st", st, raising=False)
    monkeypatch.setattr(ui_session, "_ST_OK", True, raising=False)
    return st


# ---------------------------------------------------------------------------
# El fallo que motivo el rediseno
# ---------------------------------------------------------------------------

class TestVariosPacientes:

    def test_la_pagina_aguanta_varios_pacientes(self, pagina):
        """Este test falla con la version anterior de la pagina."""
        _sembrar(3)
        page_patients.run()           # no debe levantar DuplicateId
        assert "[dataframe]" in pagina.texto_completo()

    def test_solo_se_dibujan_las_graficas_del_paciente_elegido(self, pagina):
        _sembrar(3)
        page_patients.run()
        ventanas = [w for w in pagina.widgets
                    if w[0] == "selectbox" and str(w[2]).startswith("ventana_")]
        assert len(ventanas) == 1, (
            "Se dibuja una grafica por paciente: con muchos pacientes la "
            "pagina tarda muchisimo y vuelve el problema de los IDs."
        )

    def test_el_doble_detecta_de_verdad_los_ids_repetidos(self, pagina):
        """
        Sin esto, el test de arriba podria pasar porque el doble no mira
        nada. Comprobamos que la regla existe.
        """
        pagina.selectbox("Ventana temporal", ["a", "b"])
        with pytest.raises(DuplicateId):
            pagina.selectbox("Ventana temporal", ["a", "b"])


# ---------------------------------------------------------------------------
# Busqueda
# ---------------------------------------------------------------------------

class TestBusqueda:

    def test_sin_texto_salen_todos(self, pagina):
        _sembrar(3)
        page_patients.run()
        assert "3 paciente(s) registrados" in pagina.texto_completo()

    def test_filtra_por_parte_del_nombre(self, pagina):
        _sembrar(3)
        pagina.respuestas[("text_input", "Buscar por nombre")] = "Prueba 1"
        page_patients.run()
        assert "1 de 3 paciente(s)" in pagina.texto_completo()

    def test_sin_coincidencias_lo_dice(self, pagina):
        _sembrar(3)
        pagina.respuestas[("text_input", "Buscar por nombre")] = "Zzz"
        page_patients.run()
        assert "Ningún paciente coincide" in pagina.texto_completo()

    def test_la_busqueda_ignora_mayusculas(self, pagina):
        _sembrar(2)
        pagina.respuestas[("text_input", "Buscar por nombre")] = "pRuEbA 0"
        page_patients.run()
        assert "1 de 2 paciente(s)" in pagina.texto_completo()


# ---------------------------------------------------------------------------
# Acciones: el motivo de la pagina
# ---------------------------------------------------------------------------

class TestAcciones:

    def _pulsar(self, pagina, etiqueta):
        pagina.session_state["role"] = "admin"
        pagina.respuestas[("button", etiqueta)] = True
        with pytest.raises(Rerun):
            page_patients.run()

    def test_nuevo_triaje_lleva_al_triaje_con_el_paciente(self, pagina):
        _sembrar(2)
        primero = db.list_patients()[0]["id"]   # el que muestra el selector
        self._pulsar(pagina, "Nuevo triaje")
        assert pagina.session_state["pagina"] == "Triaje"
        assert pagina.session_state["paciente_id"] == primero

    def test_el_paciente_elegido_se_recuerda_al_volver(self, pagina):
        """
        Sin esto, volver de otra pagina te deja siempre en el primero de la
        lista y hay que buscar otra vez.
        """
        ids = _sembrar(3)
        pagina.session_state["paciente_id"] = ids[2]
        page_patients.run()
        assert pagina.session_state["paciente_id"] == ids[2]

    def test_el_plan_lleva_a_su_pagina(self, pagina):
        _sembrar(1)
        self._pulsar(pagina, "Alimentación y ejercicio")
        assert pagina.session_state["pagina"] == "Alimentación y ejercicio"

    def test_el_informe_lleva_a_su_pagina(self, pagina):
        _sembrar(1)
        self._pulsar(pagina, "Informe integral")
        assert pagina.session_state["pagina"] == "Informe integral"

    def test_el_destino_existe_en_el_menu(self):
        """
        Un boton que apunte a una etiqueta inexistente no da error: deja al
        usuario en otra pagina sin explicacion.
        """
        import importlib.util
        import sys
        from pathlib import Path
        raiz = Path(__file__).resolve().parent.parent
        if "tapia" not in sys.modules:
            import conftest  # noqa: F401
        spec = importlib.util.spec_from_file_location("_app_acc", raiz / "streamlit_app.py")
        app = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(app)
        for etiqueta in ["Triaje", "Alimentación y ejercicio", "Informe integral"]:
            assert etiqueta in app.all_pages

    def test_el_consultor_no_ve_acciones_que_no_puede_abrir(self, pagina):
        _sembrar(1)
        pagina.session_state["role"] = "consultor"
        page_patients.run()
        texto = pagina.texto_completo()
        etiquetas = [w[1] for w in pagina.widgets if w[0] == "button"]
        assert "Nuevo triaje" not in etiquetas or "no permite" in texto


# ---------------------------------------------------------------------------
# Borrado
# ---------------------------------------------------------------------------

class TestBorrado:

    def test_un_solo_clic_no_borra_nada(self, pagina):
        ids = _sembrar(1)
        pagina.respuestas[("button", "Eliminar")] = True
        with pytest.raises(Rerun):
            page_patients.run()
        assert db.get_by_patient(ids[0]), "Un clic no puede borrar el historial"
        assert pagina.session_state[f"confirmar_borrado_{ids[0]}"] is True

    def test_hace_falta_confirmar(self, pagina):
        ids = _sembrar(1)
        pagina.session_state[f"confirmar_borrado_{ids[0]}"] = True
        pagina.respuestas[("button", "Sí, eliminar")] = True
        with pytest.raises(Rerun):
            page_patients.run()
        assert db.get_by_patient(ids[0]) == []

    def test_cancelar_deja_los_datos(self, pagina):
        ids = _sembrar(1)
        pagina.session_state[f"confirmar_borrado_{ids[0]}"] = True
        pagina.respuestas[("button", "Cancelar")] = True
        with pytest.raises(Rerun):
            page_patients.run()
        assert db.get_by_patient(ids[0])
        assert f"confirmar_borrado_{ids[0]}" not in pagina.session_state


# ---------------------------------------------------------------------------
# Sin pacientes
# ---------------------------------------------------------------------------

class TestVacio:

    def test_explica_como_empezar(self, pagina):
        page_patients.run()
        assert "Se crean al guardar el primer triaje" in pagina.texto_completo()

    def test_ofrece_ir_al_triaje(self, pagina):
        pagina.respuestas[("button", "Ir a Triaje")] = True
        with pytest.raises(Rerun):
            page_patients.run()
        assert pagina.session_state["pagina"] == "Triaje"


class TestPreseleccionEnLasDemasPaginas:
    """
    El boton de Pacientes deja el paciente en session_state; el plan y el
    informe tienen que preseleccionarlo. Si alguien quita el index= del
    selectbox, el usuario vuelve a caer siempre en el primero de la lista.
    """

    FICHEROS = ["page_lifestyle.py", "page_patient_report.py"]

    def _selectbox_de_paciente(self, fichero):
        import ast
        from pathlib import Path as _P
        raiz = _P(__file__).resolve().parent.parent / "ui" / "streamlit_pages"
        for nodo in ast.walk(ast.parse((raiz / fichero).read_text(encoding="utf-8"))):
            if (isinstance(nodo, ast.Call)
                    and isinstance(nodo.func, ast.Attribute)
                    and nodo.func.attr == "selectbox"
                    and nodo.args
                    and isinstance(nodo.args[0], ast.Constant)
                    and "paciente" in str(nodo.args[0].value).lower()):
                return nodo
        return None

    def test_el_plan_y_el_informe_preseleccionan(self):
        for fichero in self.FICHEROS:
            nodo = self._selectbox_de_paciente(fichero)
            assert nodo is not None, f"{fichero}: no encuentro el selector de paciente"
            claves = {k.arg for k in nodo.keywords}
            assert "index" in claves, (
                f"{fichero}: el selector de paciente no usa index=, "
                "asi que ignora el paciente que venia de Pacientes."
            )

    def test_index_of_patient_encuentra_al_paciente(self, pagina):
        ids = _sembrar(3)
        pacientes = db.list_patients()
        pagina.session_state["paciente_id"] = pacientes[2]["id"]
        assert ui_session.index_of_patient(pacientes) == 2

    def test_sin_paciente_devuelve_el_primero(self, pagina):
        _sembrar(2)
        assert ui_session.index_of_patient(db.list_patients()) == 0

    def test_un_paciente_borrado_no_rompe_el_selector(self, pagina):
        _sembrar(2)
        pagina.session_state["paciente_id"] = 9999
        assert ui_session.index_of_patient(db.list_patients()) == 0
