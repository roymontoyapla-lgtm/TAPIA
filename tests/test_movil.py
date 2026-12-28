# -*- coding: utf-8 -*-
"""
Icono de TAPIA en la pantalla de inicio del movil.

Si falla cualquiera de estas piezas no salta ningun error: el icono
simplemente no aparece y el movil pone una captura borrosa de la pagina.
Por eso se comprueban todas por separado.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest
from PIL import Image

from tapia.ui import movil

RAIZ = Path(__file__).resolve().parent.parent
ESTATICOS = RAIZ / "static"


# ---------------------------------------------------------------------------
# Los ficheros
# ---------------------------------------------------------------------------

class TestIconos:

    @pytest.mark.parametrize("lado", [32, 180, 192, 512])
    def test_existe_cada_tamano(self, lado):
        assert (ESTATICOS / f"icono-{lado}.png").is_file()

    @pytest.mark.parametrize("lado", [32, 180, 192, 512])
    def test_es_cuadrado_y_del_tamano_que_dice(self, lado):
        with Image.open(ESTATICOS / f"icono-{lado}.png") as im:
            assert im.size == (lado, lado)

    @pytest.mark.parametrize("lado", [32, 180, 192, 512])
    def test_es_opaco(self, lado):
        """
        iOS compone los PNG con transparencia sobre negro, y el logo es azul
        oscuro: con alfa se volveria invisible.
        """
        with Image.open(ESTATICOS / f"icono-{lado}.png") as im:
            assert im.mode == "RGB", f"icono-{lado}.png tiene canal alfa"

    def test_el_dibujo_no_toca_los_bordes(self):
        """
        El sistema recorta el icono con esquinas redondeadas. Sin margen, la
        marca se corta.
        """
        with Image.open(ESTATICOS / "icono-180.png") as im:
            pix = im.convert("RGB").load()
            lado = im.width
            borde = []
            for i in range(lado):
                borde += [pix[i, 0], pix[i, lado - 1], pix[0, i], pix[lado - 1, i]]
            assert all(c == (255, 255, 255) for c in borde), (
                "la marca llega al borde del icono y el movil la recortara"
            )


class TestManifest:

    @pytest.fixture
    def datos(self):
        return json.loads((ESTATICOS / "manifest.json").read_text(encoding="utf-8"))

    def test_es_json_valido(self, datos):
        assert isinstance(datos, dict)

    @pytest.mark.parametrize("clave", ["name", "short_name", "start_url",
                                       "display", "icons", "theme_color"])
    def test_tiene_lo_que_pide_android(self, datos, clave):
        assert datos.get(clave)

    def test_se_abre_como_aplicacion(self, datos):
        """Sin 'standalone' se abre dentro del navegador, con su barra."""
        assert datos["display"] == "standalone"

    def test_los_iconos_que_declara_existen(self, datos):
        for icono in datos["icons"]:
            nombre = icono["src"].rsplit("/", 1)[-1]
            assert (ESTATICOS / nombre).is_file(), f"falta {nombre}"

    def test_el_nombre_corto_cabe_bajo_el_icono(self, datos):
        """Mas de doce caracteres y el movil lo corta con puntos suspensivos."""
        assert len(datos["short_name"]) <= 12


# ---------------------------------------------------------------------------
# El cableado
# ---------------------------------------------------------------------------

class TestConfiguracion:

    def test_la_carpeta_static_se_sirve(self):
        """
        Sin enableStaticServing los iconos dan 404 y no se entera nadie:
        el movil se limita a no poner icono.
        """
        config = tomllib.loads(
            (RAIZ / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
        assert config["server"].get("enableStaticServing") is True

    def test_las_rutas_apuntan_a_donde_streamlit_sirve(self):
        for ruta in (movil.ICONO_APPLE, movil.ICONO_CHICO, movil.MANIFEST):
            assert ruta.startswith("/app/static/"), ruta
            assert (ESTATICOS / ruta.rsplit("/", 1)[-1]).is_file(), ruta


class TestEtiquetas:

    def _buscar(self, etiqueta, clave, valor):
        for tag, attrs in movil._ETIQUETAS:
            if tag == etiqueta and attrs.get(clave) == valor:
                return attrs
        return None

    def test_declara_el_icono_de_apple(self):
        attrs = self._buscar("link", "rel", "apple-touch-icon")
        assert attrs, "sin apple-touch-icon iOS usa una captura de la pagina"
        assert attrs["href"] == movil.ICONO_APPLE
        assert attrs["sizes"] == "180x180"

    def test_declara_el_manifest(self):
        assert self._buscar("link", "rel", "manifest")

    @pytest.mark.parametrize("nombre", [
        "apple-mobile-web-app-capable",
        "mobile-web-app-capable",
        "apple-mobile-web-app-title",
        "theme-color",
    ])
    def test_declara_las_metaetiquetas(self, nombre):
        assert self._buscar("meta", "name", nombre)

    def test_el_nombre_bajo_el_icono_es_tapia(self):
        attrs = self._buscar("meta", "name", "apple-mobile-web-app-title")
        assert attrs["content"] == "TAPIA"

    def test_cada_etiqueta_tiene_clave_distinta(self):
        """La clave evita que se dupliquen en cada repintado de Streamlit."""
        claves = [movil._clave(t, a) for t, a in movil._ETIQUETAS]
        assert len(claves) == len(set(claves))

    def test_el_color_es_el_del_tema(self):
        from tapia.ui.theme import ACENTO
        assert movil.COLOR == ACENTO


class TestScript:

    def test_mete_las_etiquetas_en_la_cabecera_del_padre(self):
        s = movil._script()
        assert "window.parent.document" in s
        assert "doc.head.appendChild" in s

    def test_no_repite_una_etiqueta_que_ya_existe(self):
        s = movil._script()
        assert "querySelector" in s and "data-tapia" in s

    def test_aguanta_que_el_origen_sea_distinto(self):
        """Si no se puede leer el documento padre, sale sin romper nada."""
        s = movil._script()
        assert "try" in s and "catch" in s

    def test_lleva_todas_las_etiquetas(self):
        s = movil._script()
        for _, attrs in movil._ETIQUETAS:
            marca = attrs.get("rel") or attrs.get("name")
            assert marca in s, marca

    def test_el_json_incrustado_es_valido(self):
        s = movil._script()
        crudo = re.search(r"var etiquetas = (\[.*?\]);", s, re.S).group(1)
        assert len(json.loads(crudo)) == len(movil._ETIQUETAS)


class TestInject:

    def test_no_ocupa_sitio_en_la_pagina(self, monkeypatch):
        llamadas = []
        monkeypatch.setattr(movil.components, "html",
                            lambda *a, **k: llamadas.append((a, k)))
        movil.inject()
        assert llamadas, "inject() no dibuja nada"
        _, kwargs = llamadas[0]
        assert kwargs.get("height") == 0
