# -*- coding: utf-8 -*-
"""
Doble de Streamlit que aplica la regla de los IDs.

El MagicMock que usan otros tests deja pasar el fallo que tumbaba la pagina
de Pacientes: dos widgets identicos sin `key` dan
StreamlitDuplicateElementId y rompen la pagina entera. Un mock no lo nota
porque acepta cualquier llamada.

Este doble registra (tipo, etiqueta, opciones) de cada widget y levanta
DuplicateId si el mismo trio aparece dos veces sin `key`, igual que
Streamlit. Asi un test puede ejecutar run() de una pagina con varios
pacientes y ver el fallo sin levantar un navegador.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Dict, List, Optional


class DuplicateId(Exception):
    """Dos widgets con el mismo ID automatico, como en Streamlit."""


class Rerun(Exception):
    """st.rerun(): corta la ejecucion, como hace Streamlit."""


class BotonEnFormulario(Exception):
    """st.button dentro de st.form: Streamlit solo admite form_submit_button."""


class _Estado(dict):
    """session_state: dict con acceso por atributo."""

    def __getattr__(self, nombre):
        try:
            return self[nombre]
        except KeyError as e:
            raise AttributeError(nombre) from e

    def __setattr__(self, nombre, valor):
        self[nombre] = valor


class FakeStreamlit:
    """
    Registra lo dibujado y devuelve valores fijados de antemano.

    - `respuestas`: {(tipo, etiqueta): valor} para decidir que devuelve un
      widget concreto (por ejemplo que un boton se ha pulsado).
    - `textos`: todo lo escrito, para comprobar mensajes.
    - `widgets`: los IDs usados, para los tests de duplicados.
    """

    def __init__(self, respuestas: Optional[Dict[Any, Any]] = None):
        self.respuestas: Dict[Any, Any] = respuestas or {}
        self.textos: List[str] = []
        self.widgets: List[tuple] = []
        self._ids: set = set()
        self.session_state = _Estado()
        self.reruns = 0
        self.en_formulario = False

    # -- registro de IDs ----------------------------------------------------

    def _registrar(self, tipo: str, etiqueta: Any = "", extra: Any = "",
                   key: Optional[str] = None) -> None:
        ident = ("key", key) if key is not None else (tipo, str(etiqueta), str(extra))
        if ident in self._ids:
            raise DuplicateId(
                f"Hay varios elementos {tipo} con el mismo ID automatico "
                f"({etiqueta!r}). Pasa un argumento key distinto."
            )
        self._ids.add(ident)
        # (tipo, etiqueta, key): los tests filtran por tipo aunque haya key.
        self.widgets.append((tipo, str(etiqueta), key))

    def _valor(self, tipo: str, etiqueta: Any, por_defecto: Any,
               key: Optional[str] = None) -> Any:
        """
        Valor fijado por el test. Se puede pedir por clave ("key", "x"), por
        tipo y etiqueta, o solo por etiqueta.
        """
        if key is not None and ("key", key) in self.respuestas:
            return self.respuestas[("key", key)]
        if (tipo, etiqueta) in self.respuestas:
            return self.respuestas[(tipo, etiqueta)]
        return self.respuestas.get(etiqueta, por_defecto)

    # -- texto --------------------------------------------------------------

    def _escribir(self, *args, **kwargs):
        self.textos.extend(str(a) for a in args)

    title = caption = header = subheader = markdown = write = _escribir
    info = warning = error = success = code = text = _escribir

    def divider(self):
        pass

    def dataframe(self, datos=None, **kwargs):
        self.textos.append("[dataframe]")

    def plotly_chart(self, fig=None, **kwargs):
        self.textos.append("[grafica]")

    def metric(self, label="", value="", delta=None, **kwargs):
        self.textos.append(f"{label}: {value}" + (f" ({delta})" if delta else ""))

    # -- contenedores -------------------------------------------------------

    def __enter__(self):
        return self

    def __exit__(self, *excepcion):
        return False

    def columns(self, spec, **kwargs):
        n = spec if isinstance(spec, int) else len(spec)
        return [self for _ in range(n)]

    @contextmanager
    def _contenedor(self, *args, **kwargs):
        yield self

    expander = _contenedor
    container = _contenedor
    spinner = _contenedor

    @contextmanager
    def form(self, *args, **kwargs):
        anterior = self.en_formulario
        self.en_formulario = True
        try:
            yield self
        finally:
            self.en_formulario = anterior

    def form_submit_button(self, label="", **kwargs):
        self._registrar("form_submit_button", label, key=kwargs.get("key"))
        return bool(self._valor("form_submit_button", label, False, key=kwargs.get("key")))
    sidebar = property(lambda self: self)

    def tabs(self, etiquetas):
        return [self for _ in etiquetas]

    # -- widgets ------------------------------------------------------------

    def text_input(self, label="", value="", key=None, **kwargs):
        self._registrar("text_input", label, key=key)
        return self._valor("text_input", label, value, key=key)

    def selectbox(self, label="", options=(), index=0, key=None, **kwargs):
        opciones = list(options)
        self._registrar("selectbox", label, opciones, key=key)
        elegido = self._valor("selectbox", label, None, key=key)
        if elegido is not None:
            return elegido
        if not opciones:
            return None
        return opciones[index if 0 <= index < len(opciones) else 0]

    def button(self, label="", key=None, **kwargs):
        if self.en_formulario:
            raise BotonEnFormulario(
                f"st.button({label!r}) dentro de st.form: usa "
                "form_submit_button o sacalo del formulario."
            )
        self._registrar("button", label, key=key)
        return bool(self._valor("button", label, False, key=key))

    def download_button(self, label="", data=None, key=None, **kwargs):
        if self.en_formulario:
            raise BotonEnFormulario(
                f"st.download_button({label!r}) dentro de st.form."
            )
        self._registrar("download_button", label, key=key)
        return False

    def checkbox(self, label="", value=False, key=None, **kwargs):
        self._registrar("checkbox", label, key=key)
        return bool(self._valor("checkbox", label, value, key=key))

    def number_input(self, label="", value=0, key=None, **kwargs):
        self._registrar("number_input", label, key=key)
        return self._valor("number_input", label, value, key=key)

    def file_uploader(self, label="", key=None, **kwargs):
        self._registrar("file_uploader", label, key=key)
        return self._valor("file_uploader", label, None, key=key)

    def slider(self, label="", min_value=0, max_value=10, value=None, key=None, **kwargs):
        self._registrar("slider", label, key=key)
        return self._valor("slider", label, value if value is not None else min_value, key=key)

    # -- control de flujo ---------------------------------------------------

    def rerun(self):
        self.reruns += 1
        raise Rerun()

    stop = rerun

    def __getattr__(self, nombre):
        """Cualquier otra llamada de Streamlit no hace nada."""
        def _nada(*args, **kwargs):
            return None
        return _nada

    # -- ayudas para los tests ---------------------------------------------

    def texto_completo(self) -> str:
        return "\n".join(self.textos)
