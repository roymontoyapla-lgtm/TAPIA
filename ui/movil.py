# -*- coding: utf-8 -*-
"""
Icono y nombre de TAPIA en la pantalla de inicio del movil.

Al anadir una web a la pantalla de inicio, iOS y Android buscan en la
cabecera del documento un icono declarado. Si no lo encuentran, iOS pega una
captura de la pagina y Android usa el favicon escalado: en los dos casos sale
un cuadro borroso sin identidad.

Streamlit no deja tocar el <head> de su index.html, asi que las etiquetas se
inyectan desde un componente. El componente corre en un iframe del mismo
origen, de modo que puede escribir en `window.parent.document.head`.

Los ficheros salen de static/, que Streamlit sirve en /app/static/ gracias a
`enableStaticServing = true` en .streamlit/config.toml.
"""

from __future__ import annotations

import streamlit as st
import streamlit.components.v1 as components

BASE = "/app/static"

ICONO_APPLE = f"{BASE}/icono-180.png"
ICONO_CHICO = f"{BASE}/icono-32.png"
MANIFEST    = f"{BASE}/manifest.json"

NOMBRE = "TAPIA"
COLOR  = "#0071e3"   # el mismo azul de accion del tema

# Cada entrada es (etiqueta, atributos). Se insertan una sola vez: si ya
# existe una con el mismo identificador, se actualiza en lugar de duplicarse.
_ETIQUETAS = [
    ("link", {"rel": "apple-touch-icon", "sizes": "180x180", "href": ICONO_APPLE}),
    ("link", {"rel": "icon", "type": "image/png", "sizes": "32x32", "href": ICONO_CHICO}),
    ("link", {"rel": "manifest", "href": MANIFEST}),
    ("meta", {"name": "apple-mobile-web-app-capable", "content": "yes"}),
    ("meta", {"name": "mobile-web-app-capable", "content": "yes"}),
    ("meta", {"name": "apple-mobile-web-app-title", "content": NOMBRE}),
    ("meta", {"name": "application-name", "content": NOMBRE}),
    ("meta", {"name": "apple-mobile-web-app-status-bar-style", "content": "default"}),
    ("meta", {"name": "theme-color", "content": COLOR}),
]


def _clave(etiqueta: str, attrs: dict) -> str:
    """Identificador estable para no repetir la etiqueta en cada repintado."""
    return f"tapia-{etiqueta}-{attrs.get('rel') or attrs.get('name')}"


def _script() -> str:
    import json
    datos = [
        {"tag": etiqueta, "attrs": attrs, "key": _clave(etiqueta, attrs)}
        for etiqueta, attrs in _ETIQUETAS
    ]
    return f"""
<script>
(function () {{
  var doc;
  try {{
    doc = window.parent.document;
  }} catch (e) {{
    return;                      // otro origen: no hay nada que hacer
  }}
  if (!doc || !doc.head) {{ return; }}
  var etiquetas = {json.dumps(datos)};
  etiquetas.forEach(function (e) {{
    var el = doc.head.querySelector('[data-tapia="' + e.key + '"]');
    if (!el) {{
      el = doc.createElement(e.tag);
      el.setAttribute('data-tapia', e.key);
      doc.head.appendChild(el);
    }}
    Object.keys(e.attrs).forEach(function (a) {{
      el.setAttribute(a, e.attrs[a]);
    }});
  }});
}})();
</script>
"""


def inject() -> None:
    """
    Declara el icono en la cabecera. Se llama una vez al arrancar, justo
    despues de set_page_config, como el tema.
    """
    components.html(_script(), height=0, width=0)
