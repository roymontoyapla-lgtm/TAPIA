# -*- coding: utf-8 -*-
"""
Un solo sitio donde cambiar el modelo.

`core/patient_report.py` y `core/lab_analyzer.py` llevaban el nombre del
modelo escrito a mano, asi que cambiar config.yaml solo afectaba a dos de
los cuatro puntos de entrada de IA: uno creia haberlo cambiado en toda la
aplicacion y no era verdad.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from tapia.core.config import cfg

RAIZ = Path(__file__).resolve().parent.parent

# Los cuatro modulos que llaman a la IA.
MODULOS = [
    "ai/gpt_client.py",
    "ai/lifestyle_client.py",
    "core/patient_report.py",
    "core/lab_analyzer.py",
]


class TestSinModelosEscritosAMano:

    @pytest.mark.parametrize("fichero", MODULOS)
    def test_el_modelo_sale_de_la_configuracion(self, fichero):
        """
        Busca `model="claude-..."` como literal en una llamada. Tiene que
        venir de cfg.ai, no de una cadena en el codigo.
        """
        ruta = RAIZ / fichero
        arbol = ast.parse(ruta.read_text(encoding="utf-8"))
        literales = []
        for nodo in ast.walk(arbol):
            if not isinstance(nodo, ast.Call):
                continue
            for clave in nodo.keywords:
                if (clave.arg == "model"
                        and isinstance(clave.value, ast.Constant)
                        and isinstance(clave.value.value, str)):
                    literales.append((nodo.lineno, clave.value.value))
        assert literales == [], (
            f"{fichero}: modelo escrito a mano en {literales}. "
            "Usa cfg.ai.anthropic_model o cfg.ai.anthropic_vision_model."
        )

    def test_ningun_identificador_de_modelo_suelto_en_el_codigo(self):
        """Ni siquiera en comentarios o cadenas sueltas de esos modulos."""
        patron = re.compile(r"claude-(sonnet|opus|haiku|fable)-\d")
        encontrados = []
        for fichero in MODULOS:
            texto = (RAIZ / fichero).read_text(encoding="utf-8")
            for n, linea in enumerate(texto.splitlines(), 1):
                if patron.search(linea):
                    encontrados.append(f"{fichero}:{n}  {linea.strip()}")
        assert encontrados == [], "\n".join(encontrados)


class TestConfiguracion:

    def test_hay_modelo_de_texto_y_de_vision(self):
        assert cfg.ai.anthropic_model
        assert cfg.ai.anthropic_vision_model

    def test_son_distintos(self):
        """
        La lectura de analiticas va sobre fotos y necesita el modelo con
        mejor vision; el resto es texto.
        """
        assert cfg.ai.anthropic_vision_model != cfg.ai.anthropic_model

    @pytest.mark.parametrize("clave", ["anthropic_model", "anthropic_vision_model"])
    def test_tienen_forma_de_identificador_de_modelo(self, clave):
        valor = getattr(cfg.ai, clave)
        assert re.fullmatch(r"claude-[a-z]+-\d+(-\d+)?", valor), valor
