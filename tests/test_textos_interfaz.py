# -*- coding: utf-8 -*-
"""
Dos cosas que se rompen en silencio al tocar la interfaz:

1. Una pagina que esta en all_pages pero no en GRUPOS_MENU desaparece del
   menu sin dar ningun error: el usuario simplemente deja de poder entrar.
2. Las tildes. El codigo antiguo era ASCII puro, asi que al escribir texto
   nuevo es facil arrastrar la costumbre y dejar "Analisis clinico".

La convencion vigente: el texto que ve el usuario lleva tildes; los
identificadores, las claves de session_state, los comentarios y los
docstrings siguen en ASCII.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def sin_tildes(texto: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", texto)
                   if unicodedata.category(c) != "Mn")

# Palabras que en castellano SIEMPRE llevan tilde. Si aparecen sin ella
# dentro de una cadena de la interfaz, es un descuido.
CON_TILDE = {
    "analisis": "análisis", "clinico": "clínico", "clinica": "clínica",
    "clinicos": "clínicos", "clinicas": "clínicas", "medico": "médico",
    "medica": "médica", "sesion": "sesión", "gestion": "gestión",
    "informacion": "información", "configuracion": "configuración",
    "puntuacion": "puntuación", "evaluacion": "evaluación",
    "alimentacion": "alimentación", "prescripcion": "prescripción",
    "autorizacion": "autorización", "sincronizacion": "sincronización",
    "antropometria": "antropometría", "cardiaca": "cardíaca",
    "cardiaco": "cardíaco", "energia": "energía", "proteina": "proteína",
    "proteinas": "proteínas", "calorias": "calorías", "indice": "índice",
    "numero": "número", "ultimo": "último", "ultima": "última",
    "ultimos": "últimos", "ultimas": "últimas", "todavia": "todavía",
    "hipertension": "hipertensión", "vacio": "vacío", "rapido": "rápido",
    "pagina": "página", "paginas": "páginas", "segun": "según",
    "tambien": "también", "mediterranea": "mediterránea",
}
_PATRON = re.compile(r"\b(" + "|".join(sorted(CON_TILDE, key=len, reverse=True)) + r")\b")

# Cadenas que no son texto de interfaz y por tanto se quedan en ASCII.
CLAVES_DE_CODIGO = {"pagina"}


def _ficheros_de_interfaz():
    return sorted((RAIZ / "ui").rglob("*.py")) + [RAIZ / "streamlit_app.py"]


def _posiciones_de_docstring(src: str) -> set:
    """Lineas ocupadas por docstrings, que siguen en ASCII a proposito."""
    lineas = set()
    for nodo in ast.walk(ast.parse(src)):
        cuerpo = getattr(nodo, "body", None)
        if not isinstance(nodo, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)) or not cuerpo:
            continue
        pri = cuerpo[0]
        if (isinstance(pri, ast.Expr) and isinstance(pri.value, ast.Constant)
                and isinstance(pri.value.value, str)):
            lineas.update(range(pri.value.lineno, pri.value.end_lineno + 1))
    return lineas


class TestTildesEnLaInterfaz(unittest.TestCase):

    def test_el_texto_visible_lleva_tildes(self):
        fallos = []
        for fichero in _ficheros_de_interfaz():
            src = fichero.read_text(encoding="utf-8")
            docstrings = _posiciones_de_docstring(src)
            for tok in tokenize.generate_tokens(io.StringIO(src).readline):
                if tok.type != tokenize.STRING or tok.start[0] in docstrings:
                    continue
                contenido = tok.string
                for hallazgo in _PATRON.finditer(contenido):
                    palabra = hallazgo.group(0).lower()
                    if palabra in CLAVES_DE_CODIGO:
                        continue
                    fallos.append(
                        f"{fichero.name}:{tok.start[0]}  '{hallazgo.group(0)}'"
                        f" deberia ser '{CON_TILDE[palabra]}'"
                    )
        self.assertEqual(fallos, [], "Texto de interfaz sin tilde:\n" + "\n".join(fallos))


class TestMenu(unittest.TestCase):
    """GRUPOS_MENU y all_pages tienen que cubrir exactamente lo mismo."""

    def _modulo(self):
        import importlib.util
        import sys
        if "tapia" not in sys.modules:
            import conftest  # noqa: F401  (registra la raiz como paquete)
        spec = importlib.util.spec_from_file_location(
            "_app_menu", RAIZ / "streamlit_app.py")
        modulo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(modulo)
        return modulo

    def test_cada_pagina_aparece_en_un_grupo(self):
        app = self._modulo()
        en_grupos = [e for _, etiquetas in app.GRUPOS_MENU for e in etiquetas]
        self.assertEqual(
            sorted(en_grupos), sorted(app.all_pages),
            "Una pagina fuera de GRUPOS_MENU desaparece del menu sin avisar.",
        )

    def test_ninguna_pagina_en_dos_grupos(self):
        app = self._modulo()
        en_grupos = [e for _, etiquetas in app.GRUPOS_MENU for e in etiquetas]
        self.assertEqual(len(en_grupos), len(set(en_grupos)))

    def test_los_permisos_existen(self):
        from tapia.auth.auth import PERMISSIONS
        app = self._modulo()
        conocidos = {p for permisos in PERMISSIONS.values() for p in permisos}
        for etiqueta, (_, permiso) in app.all_pages.items():
            self.assertIn(permiso, conocidos, f"Permiso desconocido en '{etiqueta}'")


if __name__ == "__main__":
    unittest.main()


class TestTitulosDePagina(unittest.TestCase):
    """
    El titulo que se ve al entrar tiene que corresponderse con la entrada
    del menu que se acaba de pulsar. Cuando no coinciden ("Protección de
    datos" -> "Cumplimiento y auditoría") el usuario cree que se ha
    equivocado de sitio.
    """

    # Entrada de menu -> modulo de la pagina. El titulo debe empezar por la
    # etiqueta o la etiqueta debe empezar por el titulo (uno puede ser una
    # version mas descriptiva del otro: "Pacientes" / "Gestión de pacientes"
    # se acepta porque el titulo contiene la etiqueta).
    PAGINAS = {
        "Triaje":                   "page_triage.py",
        "Pacientes":                "page_patients.py",
        "Alimentación y ejercicio": "page_lifestyle.py",
        "Informe integral":         "page_patient_report.py",
        "Consultas guardadas":      "page_db_history.py",
        "Sesión actual":            "page_history.py",
        "Protección de datos":      "page_compliance.py",
        "Usuarios":                 "page_users.py",
        "Acerca de":                "page_about.py",
    }

    def _titulos(self, fichero: str) -> list:
        ruta = RAIZ / "ui" / "streamlit_pages" / fichero
        encontrados = []
        for nodo in ast.walk(ast.parse(ruta.read_text(encoding="utf-8"))):
            if (isinstance(nodo, ast.Call)
                    and isinstance(nodo.func, ast.Attribute)
                    and nodo.func.attr == "title"
                    and nodo.args
                    and isinstance(nodo.args[0], ast.Constant)):
                encontrados.append(nodo.args[0].value)
        return encontrados

    def _titulo(self, fichero: str) -> str:
        encontrados = self._titulos(fichero)
        if not encontrados:
            self.fail(f"{fichero} no llama a st.title con un texto literal")
        return encontrados[0]

    def test_cada_pagina_tiene_un_solo_titulo(self):
        """
        Hubo un `if header: header("A") else: st.title("B")` en cada pagina.
        Las dos ramas se desincronizaron (la app mostraba "A" y los tests
        comprobaban "B", que no se ejecutaba nunca). Un solo titulo por pagina.
        """
        for etiqueta, fichero in self.PAGINAS.items():
            with self.subTest(pagina=etiqueta):
                self.assertEqual(
                    len(self._titulos(fichero)), 1,
                    f"{fichero} tiene mas de un st.title: pueden divergir.",
                )

    VACIAS = {"de", "del", "la", "el", "y", "en", "por", "a"}

    def _palabras(self, texto: str) -> set:
        return {p for p in sin_tildes(texto).lower().split()} - self.VACIAS

    def test_el_menu_y_el_titulo_hablan_de_lo_mismo(self):
        """
        El titulo puede ser mas descriptivo que la etiqueta ("Pacientes" ->
        "Gestion de pacientes"), pero no puede hablar de otra cosa.
        """
        fallos = []
        for etiqueta, fichero in self.PAGINAS.items():
            titulo = self._titulo(fichero)
            a, b = self._palabras(etiqueta), self._palabras(titulo)
            if not (a <= b or b <= a):
                fallos.append(f"menu '{etiqueta}'  ->  titulo '{titulo}'")
        self.assertEqual(
            fallos, [],
            "El menu y el titulo de la pagina no coinciden:\n" + "\n".join(fallos),
        )

    def test_estan_todas_las_paginas(self):
        import importlib.util, sys
        if "tapia" not in sys.modules:
            import conftest  # noqa: F401
        spec = importlib.util.spec_from_file_location("_app_tit", RAIZ / "streamlit_app.py")
        app = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(app)
        self.assertEqual(sorted(self.PAGINAS), sorted(app.all_pages))
