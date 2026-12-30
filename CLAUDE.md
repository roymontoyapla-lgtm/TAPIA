# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

TAPIA es una aplicación Streamlit de triaje clínico orientativo: cruza un cuestionario,
datos de wearable, analíticas y antropometría para priorizar la cita y generar informes
y planes de alimentación y ejercicio.

## La raíz del repositorio ES el paquete `tapia`

No existe ninguna carpeta `tapia/`. Todo el código importa con `tapia.core...`,
`tapia.ui...`, etc., y el directorio raíz se registra bajo ese nombre en tiempo de
ejecución (`importlib.util.spec_from_file_location`) desde tres sitios:

- `conftest.py` — para que `pytest` funcione desde la raíz
- `streamlit_app.py` y `main.py` — al arrancar cada entrada
- `pyproject.toml` lo mapea con `package-dir = {"tapia" = "."}`

Esto existe porque el directorio clonado puede llamarse `TAPIA`, `tapia-main` o
cualquier cosa. **No sustituyas esos bloques por manipulaciones de `sys.path` que
dependan del nombre de la carpeta**, y usa siempre imports relativos (`from ...core.x`)
dentro de los módulos.

Hubo una copia duplicada del paquete en `tapia/` que se borró en `2b86d03`; si
reaparece, es un error.

## Comandos

```bash
python -m pytest                          # suite completa, desde la raíz del repo
python -m pytest tests/test_triage.py      # un fichero
python -m pytest tests/test_lifestyle.py::TestEnergy::test_bmr_hombre_mifflin   # un test
python -m pytest -k "dropbox"              # por nombre

streamlit run streamlit_app.py             # la aplicación (entrada real)
pip install -r requirements.txt
```

`pyproject.toml` fija `testpaths = ["tests"]` y `addopts = "-v --tb=short"`.

`main.py` arranca una UI de escritorio en Tkinter (`ui/app.py`) que quedó **obsoleta**:
no tiene antropometría, analíticas, planes ni multiusuario. Todo el desarrollo va a la
versión Streamlit.

## Arquitectura

### Flujo del triaje (`ui/streamlit_pages/page_triage.py`)

Es el orquestador principal; para entenderlo hay que leerlo junto a `core/triage.py`.

La pantalla es un **asistente de cuatro pasos** (`PASOS`): Paciente, Wearable,
Cuestionario y Medidas. Cada paso es una funcion `_paso_x(datos)` que dibuja sus
campos, los guarda en `session_state["triaje_datos"]` y devuelve el motivo por el
que no se puede avanzar, o `None`. Dos reglas al tocarlo:

- **No uses `st.form`.** El asistente necesita botones (Atras, Siguiente, volver a
  un paso) y `st.button` no funciona dentro de un formulario.
- **Guarda los valores en `datos`, no solo en el widget.** Streamlit borra el estado
  de un widget que deja de dibujarse, asi que las respuestas de un paso se perderian
  al pasar al siguiente.

El resultado se calcula en `_calcular_triaje()` (sin interfaz) y se guarda en
`session_state["triaje_resultado"]`, de donde `run()` lo vuelve a pintar en cada
pasada. Antes solo existia en la pasada en la que se pulsaba "Ejecutar": al pulsar
cualquier descarga, la pagina se redibujaba y el informe desaparecia.

El calculo:

1. Formulario → `PatientInfo` y `Questionnaire` (`core/models.py`).
2. Wearable → `wearables/detector.py` normaliza a dicts de TAPIA →
   `db.import_wearable_records()` (incremental) → `core/wearable.py` `filter_by_days` +
   `summarize` producen `WearableSummary` a 30 y 56 días.
3. Puntuación: `triage_ap_vs_specialist()` (AP vs especialista) y
   `urgency_score_and_bucket()` (score local) → bucket de `urgente` / `7_dias` / `2_semanas`.
4. Sumandos opcionales: `core/lab_analyzer.lab_urgency_score()` y
   `core/anthropometry.obesity_urgency_score()` añaden puntos y motivos.
5. IA: `ai/gpt_client.get_ai_urgency()` recibe un informe preliminar y devuelve su bucket.
6. `merge_buckets()` se queda siempre con **el más urgente** de local e IA; después
   `_escalar_por_score()` puede subirla aún más según el score combinado
   (umbrales `ESCALA_7_DIAS` y `ESCALA_URGENTE`). La estrategia es deliberadamente
   conservadora —solo sube, nunca baja— y está fijada en
   `tests/test_triaje_pasos.py::TestEscaladoPorScore`: no la relajes sin pedirlo.
7. `core/report.build_report()` arma el informe de texto, que se guarda cifrado y se
   exporta a PDF.

### Umbrales clínicos en `config.yaml`

Los valores clínicos (horas de sueño, pasos, FC en reposo, pesos del score, objetivos
OMS del plan, modelo de IA) viven en `config.yaml` y se leen por `core/config.py`, que
expone un único objeto `cfg`. Al añadir un umbral: entrada en `config.yaml` + clase
`_Algo` con `_deep_get(..., default=...)` + atributo en `Config`. **No claves mágicas
repartidas por el código.**

### Adaptadores de wearable

`wearables/base.py` define `NormalizedRecord` y el contrato `can_handle()` / `normalize()`.
`wearables/detector.py` prueba los adaptadores **en orden, del más específico al más
genérico**, con `TapiaAdapter` de último recurso. Al añadir uno:

- Colócalo antes de los genéricos y comprueba en los tests que **no secuestra** formatos
  ya soportados (ver `TestAppleAutoExportAdapter::test_no_secuestra_otros_formatos` en
  `tests/test_wearable_cloud.py`).
- `AppleHealthXMLAdapter` es el único que recibe `bytes` (XML o ZIP) y acepta `days=`.
- `adapter_apple_auto.py` (Health Auto Export) agrega varios puntos por día: **suma**
  pasos, ejercicio y sueño; **promedia** FC, HRV y respiraciones.

### Carga desde la nube

`wearables/cloud.py` (Dropbox sobre `requests`, sin SDK) + `wearables/sync.py`
orquestan la carga bajo demanda; el estado vive en `wearable_sync_state` para no
redescargar. Apple Health no tiene API: los JSON los deja una app del móvil en Dropbox.
Credenciales por `.env` (ver `.env.example`); `scripts/dropbox_setup.py` hace el flujo
OAuth y las escribe.

### Persistencia y cifrado

Todo pasa por `db/database.py` (SQLite, `init_db()` idempotente). `db/crypto.py` cifra
con Fernet usando la clave de `.tapia_key` (se genera sola, está en `.gitignore`).

- Van **cifrados**: nombres de paciente, texto de informes y de planes.
- `_safe_decrypt()` tolera filas antiguas en claro; úsalo al leer campos cifrados.
- `import_wearable_records()` y `save_anthropometry()` son idempotentes por
  `(patient_id, fecha)`: se pueden reejecutar sin duplicar.
- Al añadir una tabla por paciente, acuérdate de borrarla en `delete_patient_data()`
  (RGPD) y de cubrirlo con un test.

### IA: cuatro puntos de entrada, todos degradables

`ai/gpt_client.py` (urgencia), `core/lab_analyzer.py` (Claude Vision sobre fotos de
analíticas), `core/patient_report.py` (informe integral) y `ai/lifestyle_client.py`
(redacción del plan). Reglas que comparten:

- Sin clave, sin librería o con `provider` desactivado **devuelven un fallback y la app
  sigue funcionando**. Mantén ese contrato.
- **El modelo sale siempre de `config.yaml`**: `ai.anthropic_model` para texto y
  `ai.anthropic_vision_model` para la lectura de analíticas sobre fotos. Nada de
  nombres de modelo escritos en el código: `core/patient_report.py` y
  `core/lab_analyzer.py` los llevaban a mano y cambiar `config.yaml` solo afectaba a
  la mitad de la aplicación. Lo cubre `tests/test_modelos_ia.py`.
- El plan de alimentación tiene su propio presupuesto, `ai.lifestyle_max_tokens`: es
  mucho más largo que la clasificación de urgencia. Si la respuesta se corta,
  `generate_ai_lifestyle_plan()` lo marca con `truncated` y la página lo avisa.
- Anonimizan el nombre del paciente antes de enviar cuando `ai.anonymize_before_send`.
- El cálculo numérico nunca lo hace la IA: `core/lifestyle.py` calcula el plan de forma
  determinista y la IA solo lo redacta.

### Páginas, permisos y auditoría

`streamlit_app.py` registra cada página en **dos** sitios: `all_pages` como
`"Etiqueta": (función_run, "permiso")`, y `GRUPOS_MENU`, que la coloca bajo *Clínica*,
*Historial* o *Administración*. Una página que esté en `all_pages` pero no en
`GRUPOS_MENU` **desaparece del menú sin dar error**; lo cubre
`tests/test_textos_interfaz.py::TestMenu`.

El menú se dibuja con `st.button`, no con `st.radio`: el CSS que ocultaba los círculos
del radio dependía de la anidación del DOM y se rompió al actualizar Streamlit. No
vuelvas a un radio con CSS encima.

El permiso tiene que existir en `PERMISSIONS` de `auth/auth.py` (roles: admin, medico,
consultor). Cada página vuelve a comprobar el permiso con `has_permission()`.
La etiqueta del menú y el `st.title()` de la página tienen que hablar de lo mismo
(`TestTitulosDePagina`): pulsar "Protección de datos" y aterrizar en "Cumplimiento y
auditoría" hace dudar de si uno se ha equivocado de sitio.

### Icono en la pantalla de inicio del movil

`ui/movil.py` declara el icono y el nombre que usan iOS y Android al añadir
TAPIA a la pantalla de inicio. Tres piezas que tienen que estar las tres:

- `static/` con `icono-180.png` (el que mira iOS), 192 y 512 (Android) y 32
  (pestaña), **sin canal alfa**: iOS compone la transparencia sobre negro y el
  logo es azul oscuro, así que desaparecería. El dibujo lleva margen porque el
  sistema recorta con esquinas redondeadas.
- `enableStaticServing = true` en `.streamlit/config.toml`, que publica esa
  carpeta en `/app/static/`.
- La inyección en el `<head>`: Streamlit no deja tocar su `index.html`, así que
  `inject()` mete las etiquetas desde un componente que escribe en
  `window.parent.document.head`. Cada etiqueta lleva un `data-tapia` propio
  para no duplicarse en cada repintado.

Si falla cualquiera de las tres **no salta ningún error**: el móvil se limita a
poner una captura borrosa de la página. Lo cubre `tests/test_movil.py`.

### Seguridad: lo que se revisó antes de publicar

Cuatro cosas que ya mordieron una vez y tienen test de regresión en
`tests/test_seguridad.py`:

- **Nada que escriba un usuario entra en un `unsafe_allow_html` sin
  `html.escape()`.** El nombre del formulario de acceso lo escribe cualquiera
  **sin estar autenticado**, se guarda en `login_attempts` y lo ve el
  administrador: se podía inyectar un formulario de acceso falso, una capa a
  pantalla completa o una baliza al servidor del atacante. Streamlit filtra el
  JavaScript, pero no las etiquetas. Se recorta además a `MAX_USERNAME`.
- **`enableCORS = true`** en `.streamlit/config.toml`. Con `false`, Streamlit
  acepta WebSockets de cualquier origen (comprobado: respondía 101), así que
  cualquier página que visitara el usuario alcanzaba TAPIA aunque solo
  estuviera en la red local. Al servirlo tras otro nombre (Tailscale, un
  proxy), añádelo a `corsAllowedOrigins`.
- **`login()` respeta el bloqueo por intentos** (`auth.max_intentos` y
  `auth.bloqueo_minutos`). La tabla `login_attempts` existía pero solo se
  escribía y se mostraba. El bloqueo es por usuario y **temporal** a
  propósito: uno permanente dejaría fuera al admin a quien fallase aposta.
- **El borrado masivo pide el permiso `delete_data`** (solo admin) y se
  registra con `Action.DB_PURGE`. El rol `consultor`, que es de solo consulta,
  llegaba a "Eliminar todos los registros" y no quedaba rastro.

- **Las contraseñas van con `scrypt`** (`auth.scrypt_n`, formato
  `scrypt$n$r$p$hex`), no con el SHA-256 simple de antes. `_verify_password()`
  acepta los dos formatos y, al entrar bien con uno antiguo, `login()` lo
  rehace solo: nadie tiene que reiniciar su clave. Las comparaciones usan
  `hmac.compare_digest`. Por encima de `n = 16384` OpenSSL rechaza el cálculo
  con su límite de memoria por defecto, así que no lo subas sin probarlo en
  la máquina real.
- **`uses_legacy_default_password()` cachea su resultado** por (hash, sal).
  `streamlit_app.py` la llama en cada repintado y con scrypt eso son ~40 ms
  por clic. La caché se invalida sola al cambiar la contraseña.

Pendiente y conocido: el hash del admin quedó en el historial público de git
en el commit `08cfeca`. Es del esquema antiguo, así que esa contraseña hay que
darla por quemada aunque ahora el esquema sea otro.

### El paciente en curso

`ui/session.py` guarda el paciente elegido en `session_state["paciente_id"]` y
expone `set_patient()`, `get_patient()`, `index_of_patient()` y
`go_to(etiqueta, patient_id)`. Sirve para que los botones de **Pacientes**
lleven al triaje, al plan o al informe sin que haya que volver a escribir el
nombre: el triaje precarga el formulario y los otros dos preseleccionan su
`selectbox` con `index=index_of_patient(...)`. El triaje vuelve a fijarlo al
guardar, para encadenar triaje -> plan.

### Probar una pagina sin navegador

`tests/fake_streamlit.py` es un doble de Streamlit que **aplica sus reglas**,
no un mock que acepta todo. Levanta:

- `DuplicateId` si dos widgets iguales no llevan `key` (asi se cayo la pagina
  de Pacientes en cuanto hubo dos pacientes con wearable);
- `BotonEnFormulario` si un `st.button` cae dentro de un `st.form` (asi se
  cayo el triaje al llegar con un paciente preseleccionado);
- `Rerun` en `st.rerun()`, para comprobar a donde navega algo.

Un `MagicMock` no detecta ninguna de las dos. Al tocar una pagina, ejecuta su
`run()` con este doble: los dos fallos anteriores solo aparecian al abrir la
aplicacion en el navegador.

Las acciones sensibles se registran con
`compliance/audit.py` (`log(Action.X, ...)`); `compliance/gdpr.py` cubre consentimiento,
exportación y borrado.

## Convenciones

- **Acentos: sí en lo que ve el usuario, no en el código.** Las etiquetas, títulos,
  captions, placeholders y mensajes llevan tildes. Los identificadores, las claves de
  `session_state` y de los `DataFrame`, los comentarios y los docstrings siguen en ASCII.
  `tests/test_textos_interfaz.py` comprueba lo primero.
  Cuidado al reponer tildes en masa: `st.session_state["pagina"]` y
  `df["sueno"]` son claves, no texto, y acentuarlas rompe la aplicación en silencio.
- Todo el contenido de cara al usuario está en español.
- Mensajes de commit: `vNN - descripcion corta` para funcionalidad; `fix - ...` o
  `limpieza - ...` para el resto.
- Los informes y planes terminan siempre con el aviso de que no sustituyen la
  valoración clínica.

## Limitaciones conocidas

- **SQLite efímero en Streamlit Cloud**: el disco se reinicia en cada despliegue, así
  que lo guardado se pierde y la base vuelve a la copia del repositorio. Es el principal
  freno para cualquier automatización.
- `tapia_history.db` **ya no está versionado**: se sacó del control de versiones en
  `82f3666`, porque viajaba en cada `git pull` y podía pisar los datos locales. Sigue
  en `.gitignore`; no lo vuelvas a añadir.
