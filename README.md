# Canonia

**Sistema de revisión y verificación automática de datos con apoyo opcional de IA.**

Canonia recibe un lote de datos (CSV, JSON y, opcionalmente, PDF o imagen), lo normaliza, lo audita con
reglas deterministas y estadística, y entrega un **reporte JSON verificable** con **triple hash SHA-256**
más un resumen ejecutivo en Markdown. Todo es reproducible: el mismo archivo con las mismas reglas
produce exactamente el mismo reporte.

---

## Tabla de contenidos

1. [Principios de diseño](#1-principios-de-diseño)
2. [Flujo del pipeline](#2-flujo-del-pipeline)
3. [Estructura del repositorio](#3-estructura-del-repositorio)
4. [Requisitos](#4-requisitos)
5. [Instalación](#5-instalación)
6. [Configuración (.env)](#6-configuración-env)
7. [Cómo correr el sistema](#7-cómo-correr-el-sistema)
8. [Cómo probar el sistema](#8-cómo-probar-el-sistema)
9. [API](#9-api)
10. [Convención de hashes (triple integridad)](#10-convención-de-hashes-triple-integridad)
11. [Ruleset editable (`rules/default_rules.json`)](#11-ruleset-editable-rulesdefault_rulesjson)
12. [Códigos de hallazgo](#12-códigos-de-hallazgo)
13. [Normalización de la ingesta](#13-normalización-de-la-ingesta)
14. [Uso opcional de IA (Gemini)](#14-uso-opcional-de-ia-gemini)
15. [Restricciones técnicas](#15-restricciones-técnicas)
16. [Solución de problemas](#16-solución-de-problemas)

---

## 1. Principios de diseño

| Principio | Qué significa |
|---|---|
| **Offline-first** | CSV y JSON se procesan 100 % sin red ni IA. La IA es opcional y nunca decide nada determinista. |
| **Stateless** | Sin base de datos, sin ORM, sin colas. Cada petición es independiente. |
| **Determinista** | Hallazgos ordenados, sin marcas de tiempo en el reporte: misma entrada → misma salida. |
| **Verificable** | Triple hash SHA-256: archivo crudo, reglas canónicas y datos normalizados. |
| **Configurable por archivo** | Reglas, columnas, umbrales y severidades viven en un JSON; no hay que tocar código. |
| **Degradación controlada** | Sin `GEMINI_API_KEY`: PDF/imagen devuelven `422` explícito y el Markdown usa plantilla determinista. |

## 2. Flujo del pipeline

```
ENTRADA: archivo crudo (multipart)
 │
 ├─ 1. CUSTODIA INICIAL
 │     raw_file_sha256   = SHA-256(bytes crudos)
 │     rules_loader      = carga y valida rules/default_rules.json
 │     rules_sha256      = SHA-256(JSON canónico, sort_keys=True)
 │
 ├─ Rama según formato
 │     CSV / JSON ───────────────────────────────┐
 │     PDF / imagen ─ FASE 0 (IA) ───────────────┤
 │        sin API key → 422 explícito            │
 │        con API key → JSON, source="ai_extracted"
 │                                               ▼
 ├─ FASE 1  Normalización canónica     ingestion.py
 │     DataFrame estándar · valida columnas obligatorias del ruleset (único punto)
 │     normalized_payload_sha256 = SHA-256(DataFrame canónico)
 │
 ├─ FASE 2  Motor determinista         rules_engine.py
 │     ERR_NULL · ERR_TYPE · ERR_DATE · ERR_DUP  (trazabilidad por índice e ID)
 │
 ├─ FASE 3  Motor estadístico          stats_engine.py
 │     coerción segura → filtra nulos, ERR_TYPE y montos ≤ 0 → IQR y Z-Score
 │     marca WARN_OUTLIER_IQR / WARN_OUTLIER_ZSCORE conservando el índice original
 │
 └─ FASE 4  Evidencia reproducible     report_builder.py
       Reporte técnico JSON (triple hash + hallazgos)
       Markdown ejecutivo:  con GEMINI_API_KEY → redacción IA (solo lee el JSON)
                            sin API key / offline → plantilla determinista
```

## 3. Estructura del repositorio

```
Canonia/
├── app/
│   ├── __init__.py
│   ├── main.py              # Endpoints FastAPI (/audit/batch, /health) y orquestación del pipeline
│   ├── config.py            # Variables de entorno (RULES_PATH, GEMINI_API_KEY, GEMINI_MODEL)
│   ├── schemas.py           # Contratos Pydantic v2 (AuditReport, HashesBundle, Finding...)
│   ├── errors.py            # Excepciones controladas con código HTTP y código de error estable
│   ├── core/
│   │   ├── hashing.py       # SHA-256: raw_file, rules canónico y payload normalizado
│   │   ├── rules_loader.py  # Carga, valida esquema y hashea el ruleset
│   │   ├── ingestion.py     # CSV/JSON/IA → DataFrame canónico + validación de columnas (1 solo punto)
│   │   ├── rules_engine.py  # Reglas deterministas dinámicas (ERR_*)
│   │   ├── stats_engine.py  # IQR y Z-Score con coerción segura y filtros previos
│   │   └── report_builder.py# Reporte JSON verificable + Markdown determinista (o IA)
│   └── services/
│       └── ai_service.py    # Opcional: extracción PDF/imagen y redacción con Gemini
├── rules/
│   └── default_rules.json   # Esquema, columnas obligatorias, reglas ERR_* y umbrales IQR/Z-Score
├── sample_data/
│   ├── valid_batch.csv      # Lote limpio de referencia (12 filas)
│   ├── dirty_batch.csv      # Nulos, duplicado, fechas malas, tipo inválido, montos ≤ 0 y outlier
│   └── sample_batch.json    # Mismos datos que valid_batch.csv en formato JSON
├── tests/
│   ├── conftest.py                 # Fixtures: modo offline forzado, cliente HTTP, rulesets temporales
│   ├── test_ingestion_hashing.py   # Triple hash en orden correcto y fuente correcta
│   ├── test_rules_engine.py        # Códigos ERR_* con reglas por defecto y personalizadas
│   ├── test_stats_engine.py        # IQR/Z-Score y aislamiento frente a ERR_TYPE/nulos/≤ 0
│   ├── test_report_fallback.py     # Markdown offline, fallback de IA y rechazo 422 sin API key
│   └── test_edge_cases.py          # Archivo vacío, 1 fila, ruleset inválido, formatos raros
├── .env.example             # Plantilla de variables de entorno
├── .dockerignore
├── .gitignore
├── Dockerfile               # Imagen Python 3.12 slim, usuario sin privilegios, healthcheck
├── docker-compose.yml       # Levantamiento con un solo comando
├── requirements.txt         # Dependencias 
└── README.md
```

## 4. Requisitos

- **Python 3.12**
- Dependencias de `requirements.txt` (stack fijo): FastAPI, Uvicorn, python-multipart, Pydantic v2,
  Pandas, Pytest y google-genai.
- Opcional: **Docker** + Docker Compose v2 para el despliegue con un comando.
- Opcional: una `GEMINI_API_KEY` solo si quieres procesar PDF/imagen o redacción narrativa con IA.

## 5. Instalación

**Linux / macOS**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

**Windows (PowerShell)**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

> Si PowerShell bloquea la activación: `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`.

## 6. Configuración (.env)

Canonia lee **variables de entorno**. El archivo `.env` lo usa Docker Compose automáticamente; para
correr con Uvicorn local, exporta las variables que necesites (ver sección 7).

| Variable | Default | Descripción |
|---|---|---|
| `RULES_PATH` | `rules/default_rules.json` | Ruta del ruleset. Se relee en **cada petición**: editar el JSON no requiere reiniciar. |
| `GEMINI_API_KEY` | *(vacía)* | Opcional. Habilita extracción PDF/imagen y redacción IA del Markdown. |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Modelo de Gemini a usar cuando hay API key. |

## 7. Cómo correr el sistema

### Opción A — Local con Uvicorn

```bash
# Linux / macOS
uvicorn app.main:app --reload --port 8000
```

```powershell
# Windows PowerShell
uvicorn app.main:app --reload --port 8000
```

Con IA opcional (solo para esa sesión de terminal):

```bash
export GEMINI_API_KEY="tu-clave"          # Linux / macOS
```
```powershell
$env:GEMINI_API_KEY = "tu-clave"          # Windows PowerShell
```

Verifica que esté vivo: <http://localhost:8000/health> · Documentación interactiva: <http://localhost:8000/docs>

### Opción B — Docker Compose (un solo comando)

```bash
docker compose up --build
```

- Lee `GEMINI_API_KEY`, `GEMINI_MODEL` y `RULES_PATH` de tu `.env` (opcionales).
- Monta `./rules` como volumen de solo lectura: **editas el JSON en tu máquina y el cambio aplica en la
  siguiente petición**, sin reconstruir.
- `RULES_PATH` dentro del contenedor es relativa a `/app`.
- Detener: `Ctrl+C`, o `docker compose down`.

## 8. Cómo probar el sistema

### 8.1 Pruebas automáticas

```bash
python -m pytest -q
```

Resultado esperado: **todas las pruebas en verde** .
offline: el `conftest.py` borra `GEMINI_API_KEY` en cada prueba y la IA se simula con *monkeypatch*.

| Archivo | Qué verifica |
|---|---|
| `test_ingestion_hashing.py` | Cada hash sale de su fuente; CSV y JSON equivalentes comparten `normalized_payload_sha256`; cambiar datos/reglas altera solo el hash correspondiente. |
| `test_rules_engine.py` | `ERR_NULL/TYPE/DATE/DUP` con reglas por defecto y personalizadas (severidad, columnas, formatos, `subset`). |
| `test_stats_engine.py` | IQR y Z-Score; nulos, `ERR_TYPE` y montos ≤ 0 no contaminan las métricas; índice original conservado. |
| `test_report_fallback.py` | Markdown offline reproducible; fallback si la IA falla; PDF/imagen sin API key → `422`. |
| `test_edge_cases.py` | Archivo vacío, solo encabezado, 1 sola fila, columnas faltantes, ruleset inválido (13 variantes), `/health`. |

Ejecutar un solo archivo o prueba:

```bash
python -m pytest tests/test_stats_engine.py -v
python -m pytest -k "pdf" -v
```

### 8.2 Prueba manual con los datos de ejemplo

Con el servidor corriendo (sección 7):

```bash
# Lote limpio → status PASS, 0 hallazgos
curl -s -F "file=@sample_data/valid_batch.csv" http://localhost:8000/audit/batch | python -m json.tool

# Lote sucio → status FAIL, 7 errores y 2 advertencias
curl -s -F "file=@sample_data/dirty_batch.csv" http://localhost:8000/audit/batch | python -m json.tool

# Mismos datos en JSON → mismo normalized_payload_sha256 que el CSV limpio
curl -s -F "file=@sample_data/sample_batch.json" http://localhost:8000/audit/batch | python -m json.tool

# Forzar Markdown determinista aunque exista GEMINI_API_KEY
curl -s -F "file=@sample_data/dirty_batch.csv" -F "offline=true" http://localhost:8000/audit/batch
```

En **Windows PowerShell** usa `curl.exe` (no el alias `curl`):

```powershell
curl.exe -s -F "file=@sample_data/dirty_batch.csv" http://localhost:8000/audit/batch | python -m json.tool
```

También puedes subir archivos desde <http://localhost:8000/docs> → `POST /audit/batch` → *Try it out*.

**Resultados esperados con las reglas por defecto (versión `1.0.0`):**

| Archivo | `source_type` | Filas | Errores | Advertencias | Filas válidas p/ estadística | Veredicto |
|---|---|---:|---:|---:|---:|---|
| `valid_batch.csv` | `csv` | 12 | 0 | 0 | 12 | `PASS` |
| `sample_batch.json` | `json` | 12 | 0 | 0 | 12 | `PASS` |
| `dirty_batch.csv` | `csv` | 21 | 7 | 2 | 17 | `FAIL` |

Hashes de referencia (independientes de saltos de línea y de espacios en el JSON):

```
rules_sha256              ee36074b19137b6bf6c4869609bef0305802c788076832afbb197a206a53b105
normalized_payload_sha256 58f79162638c6cbe8f716aca6a2e0e44550842f9c841b5043d3a9125f506145d   (valid_batch.csv y sample_batch.json)
```

Hallazgos esperados en `dirty_batch.csv` (fila = índice 0-based sin contar el encabezado):

| Fila | ID | Código | Causa |
|---:|---|---|---|
| 2 | TX-103 | `ERR_NULL` | `cliente` vacío |
| 4 | TX-105 | `ERR_NULL` | `monto` vacío |
| 5 | TX-106 | `ERR_TYPE` | `monto` = `abc` |
| 6 | TX-107 | `ERR_DATE` | fecha `2024-13-45` |
| 7 | TX-108 | `ERR_DATE` | fecha `15/03/2024` |
| 8 | TX-104 | `ERR_DUP` | `id` repetido (primera vez en fila 3) |
| 16 | TX-117 | `WARN_OUTLIER_IQR` + `WARN_OUTLIER_ZSCORE` | `monto` = 98000 |
| 18 | TX-119 | `ERR_NULL` | `fecha` vacía |

Los montos `-50` y `0` (filas 9 y 10) no generan hallazgo, pero **se excluyen** del cálculo estadístico.

### 8.3 Probar la regla «sin API key»

```bash
echo "%PDF-1.4 prueba" > prueba.pdf
curl -i -F "file=@prueba.pdf" http://localhost:8000/audit/batch      # → HTTP 422 GEMINI_API_KEY_MISSING
```

### 8.4 Probar que editar reglas no requiere reiniciar

1. Corre `dirty_batch.csv` y anota `error_count` (7).
2. En `rules/default_rules.json` cambia `rules.ERR_NULL.columns` a `["id"]` y guarda.
3. Vuelve a correr la misma petición: los `ERR_NULL` de `cliente`, `monto` y `fecha` desaparecen y
   `rules_sha256` cambia.

## 9. API

### `GET /health`

Estado del servicio. Devuelve `503` con `status: "degraded"` si el ruleset es inválido.

```json
{
  "status": "ok",
  "service": "canonia",
  "version": "1.0.0",
  "gemini_configured": false,
  "rules_path": "rules/default_rules.json",
  "rules_version": "1.0.0",
  "rules_sha256": "ee36074b…"
}
```

### `POST /audit/batch`

`multipart/form-data`:

| Campo | Tipo | Obligatorio | Descripción |
|---|---|---|---|
| `file` | archivo | sí | `.csv`, `.json` (offline) · `.pdf`, `.png`, `.jpg`, `.jpeg`, `.webp` (requieren `GEMINI_API_KEY`) |
| `offline` | bool | no | `true` fuerza el Markdown determinista aunque exista `GEMINI_API_KEY`. Default `false`. |

El formato se decide por **extensión** (y, si falta, por `Content-Type`).

**Respuesta `200`** (`AuditReport`, abreviada):

```json
{
  "source_type": "csv",
  "rules_version": "1.0.0",
  "hashes": {
    "raw_file_sha256": "…",
    "rules_sha256": "ee36074b…",
    "normalized_payload_sha256": "58f79162…"
  },
  "summary": { "total_rows": 12, "error_count": 0, "warning_count": 0, "valid_stats_rows": 12 },
  "findings": [],
  "markdown_report": "# Reporte de auditoría de datos — Canonia\n…",
  "ai_used_for_narrative": false,
  "extra": {
    "status": "PASS",
    "run": { "filename": "valid_batch.csv", "columns": ["categoria", "cliente", "fecha", "id", "monto"] },
    "rules": { "path": "rules/default_rules.json", "description": "…" },
    "finding_counts": {},
    "statistics": { "status": "computed", "valid_rows": 12, "mean": 156.208333, "iqr": { "q1": 127.5, "q3": 179.75 } }
  }
}
```

Cada elemento de `findings`:

```json
{ "row_index": 16, "record_id": "TX-117", "code": "WARN_OUTLIER_IQR", "severity": "WARNING",
  "field": "monto", "message": "Valor atípico por IQR: 98000 fuera de [73, 257]." }
```

`extra.status`: `PASS` (sin hallazgos) · `PASS_WITH_WARNINGS` (solo advertencias) · `FAIL` (≥ 1 error).
Si la IA falla y se usa la plantilla, `extra.narrative_fallback_reason` explica por qué.

**Errores** — formato uniforme `{"error": {"code", "message", "details"}}`:

| HTTP | `code` | Cuándo |
|---:|---|---|
| 422 | `GEMINI_API_KEY_MISSING` | PDF/imagen sin `GEMINI_API_KEY` |
| 422 | `INGESTION_ERROR` | Archivo vacío, sin filas, CSV/JSON malformado, columnas obligatorias faltantes |
| 415 | `UNSUPPORTED_FORMAT` | Extensión no soportada |
| 502 | `AI_EXTRACTION_FAILED` | Gemini falló o devolvió una salida inválida (extracción) |
| 500 | `RULES_INVALID` | El ruleset no existe, no es JSON o no cumple el esquema (lista en `details.problems`) |
| 422 | *(FastAPI)* | Falta el campo `file` |

## 10. Convención de hashes (triple integridad)

| # | Campo | Se calcula sobre | Cambia cuando… |
|---|---|---|---|
| 1 | `raw_file_sha256` | Bytes crudos del archivo recibido, sin ningún procesamiento | cambia un solo byte del archivo (incluidos saltos de línea) |
| 2 | `rules_sha256` | Ruleset parseado y serializado con `sort_keys=True`, separadores compactos, UTF-8 | cambia cualquier valor del ruleset (el orden de claves y los espacios **no** influyen) |
| 3 | `normalized_payload_sha256` | DataFrame canónico: columnas ordenadas alfabéticamente, filas en orden de llegada, celdas `str`/`null` | cambian los **datos** normalizados |

El hash 3 **excluye metadatos de corrida** (nombre de archivo, formato de origen, versión de reglas,
fechas). Por eso un CSV y un JSON con los mismos datos comparten el hash 3 pero no el hash 1.

**Verificarlos a mano:**

```bash
# 1. raw_file_sha256
sha256sum sample_data/valid_batch.csv                         # Linux/macOS
Get-FileHash sample_data\valid_batch.csv -Algorithm SHA256   # Windows PowerShell

# 2. rules_sha256
python -c "import json,hashlib;r=json.load(open('rules/default_rules.json',encoding='utf-8-sig'));print(hashlib.sha256(json.dumps(r,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest())"
```

## 11. Ruleset editable (`rules/default_rules.json`)

Todo el comportamiento de auditoría sale de este archivo. Si es inválido, la API responde `500
RULES_INVALID` con **todos** los problemas listados en `details.problems`.

```jsonc
{
  "rules_version": "1.0.0",              // obligatorio
  "description": "…",                    // opcional

  "dataset": {
    "required_columns": ["id", "fecha", "cliente", "categoria", "monto"],  // en minúsculas; se validan al ingerir
    "id_column": "id"                    // opcional; llena record_id en los hallazgos
  },

  "rules": {                             // cada regla es opcional; si no aparece, no se evalúa
    "ERR_NULL": { "enabled": true, "severity": "ERROR", "columns": ["id", "fecha", "cliente", "monto"] },
    "ERR_TYPE": { "enabled": true, "severity": "ERROR", "numeric_columns": ["monto"] },
    "ERR_DATE": { "enabled": true, "severity": "ERROR", "date_columns": ["fecha"], "formats": ["%Y-%m-%d"] },
    "ERR_DUP":  { "enabled": true, "severity": "ERROR", "subset": ["id"] }
  },

  "statistics": {                        // bloque opcional; sin él no hay estadística
    "value_column": "monto",
    "min_valid_rows": 4,                 // menos filas válidas → estadística omitida (no es error)
    "exclude_non_positive": true,        // excluye montos <= 0 antes de calcular
    "exclude_rows_with_codes": ["ERR_TYPE"],   // Se puede añadir "ERR_DUP", "ERR_DATE"…
    "iqr":    { "enabled": true, "multiplier": 1.5 },
    "zscore": { "enabled": true, "threshold": 3.0 }
  }
}
```

> El archivo real es JSON estricto (sin comentarios); los comentarios de arriba son solo explicativos.

| Campo | Efecto |
|---|---|
| `severity` | `"ERROR"` cuenta como error (veredicto `FAIL`); `"WARNING"` como advertencia. |
| `enabled` | `false` desactiva la regla sin borrarla. |
| `ERR_DATE.formats` | Lista de formatos `strftime`; basta cumplir uno. Ej.: `["%Y-%m-%d", "%d/%m/%Y"]`. |
| `ERR_DUP.subset` | Columnas que definen la clave. Se marca cada repetición posterior a la primera; las claves con nulos no cuentan. |
| `iqr.multiplier` | Cercas de Tukey: `[Q1 − k·IQR, Q3 + k·IQR]`. |
| `zscore.threshold` | Se marca `|z| > umbral` (desviación estándar muestral, `ddof=1`). |

**Receta: adaptar Canonia a otro dataset** (ej. `pedidos` con `sku`, `fecha_pedido`, `total`)

1. Copia `rules/default_rules.json` a `rules/pedidos.json`.
2. Ajusta `required_columns`, `id_column`, las columnas de cada regla y `statistics.value_column`.
3. Sube `rules_version` a `"1.0.0-pedidos"`.
4. Apunta `RULES_PATH=rules/pedidos.json` (en `.env` o en el entorno) y reinicia **una vez**.

Cada cambio de contenido genera un `rules_sha256` distinto: queda evidencia de con qué reglas se auditó.

## 12. Códigos de hallazgo

| Código | Severidad por defecto | Fase | Significado |
|---|---|---|---|
| `ERR_NULL` | ERROR | 2 | Valor vacío en una columna obligatoria |
| `ERR_TYPE` | ERROR | 2 | Texto no numérico, `NaN`, infinito o con formato (`1,200`) en columna numérica |
| `ERR_DATE` | ERROR | 2 | Fecha que no cumple ningún formato permitido (incluye fechas imposibles como `2024-13-45`) |
| `ERR_DUP` | ERROR | 2 | Registro repetido según `subset` |
| `WARN_OUTLIER_IQR` | WARNING | 3 | Valor fuera de las cercas del rango intercuartílico |
| `WARN_OUTLIER_ZSCORE` | WARNING | 3 | Valor con `|z|` por encima del umbral |

## 13. Normalización de la ingesta

Todas las fuentes terminan en el mismo DataFrame antes de hashear y auditar:

- **Encabezados**: se recortan y pasan a minúsculas (`Monto` → `monto`); el orden de columnas no importa.
- **Celdas**: texto recortado; vacío → `null`. Los datos **no se corrigen**: un `abc` en `monto` llega como
  `abc` y lo reporta `ERR_TYPE`.
- **JSON**: acepta un arreglo de objetos o `{"records": [...]}` / `{"data": [...]}`. Los números se escriben
  de forma canónica (`10.0` → `10`) para coincidir con el CSV equivalente.
- **CSV**: delimitador detectado en el encabezado (`,` `;` tabulador `|`); UTF-8 con o sin BOM, y Latin-1 como
  respaldo. Las filas completamente vacías se ignoran.
- **Índice de fila**: `row_index` es 0-based y **no cuenta el encabezado**.
- **Columnas extra** (fuera de `required_columns`) se conservan y forman parte del hash 3.
- **Columnas obligatorias faltantes**: `422` con la lista en `details.missing_columns` (único punto de validación).

## 14. Uso opcional de IA (Gemini)

Requiere `GEMINI_API_KEY`. La IA se usa en solo dos lugares y **nunca** altera hashes, reglas ni estadística:

| Uso | Con API key | Sin API key |
|---|---|---|
| **Fase 0** — extraer tabla de PDF/imagen | Devuelve registros JSON; `source_type = "ai_extracted"` | `422 GEMINI_API_KEY_MISSING` |
| **Fase 4** — redactar el Markdown ejecutivo | La IA lee **solo** el JSON técnico; la sección de hashes se anexa de forma determinista; `ai_used_for_narrative = true` | Plantilla determinista; `ai_used_for_narrative = false` |

Si la llamada a Gemini falla durante la redacción, Canonia **no falla**: usa la plantilla y deja el motivo
en `extra.narrative_fallback_reason`. Puedes forzar el modo offline por petición con `offline=true`.

> Los datos extraídos por IA pueden contener errores de lectura: el reporte lo marca con
> `source_type: "ai_extracted"` para que se trate con más cautela.

## 15. Restricciones técnicas

- Stack fijo: FastAPI, Uvicorn, python-multipart, Pydantic v2, Pandas, Pytest, google-genai. **Sin librerías extra.**
- Sin base de datos, sin ORM, sin colas (stateless, offline-first).
- Contratos en `app/config.py` y `app/schemas.py` **intactos**.
- Triple integridad SHA-256 (sección 10).
- Sin `GEMINI_API_KEY`: PDF/imagen → `422`; narrativa → plantilla determinista.

## 16. Solución de problemas

| Síntoma | Causa probable | Solución |
|---|---|---|
| `500 RULES_INVALID` | JSON roto o esquema inválido | Revisa `error.details.problems`; valida con `GET /health` |
| `/health` responde `503` | Ruleset ilegible o inválido | Igual que arriba |
| `422` con `missing_columns` | El archivo no trae las columnas de `required_columns` | Corrige el archivo o el ruleset |
| `ModuleNotFoundError: app` al probar | Ejecutas `pytest` fuera de la raíz del repo | `cd` a la raíz y usa `python -m pytest` |
| Cambié el ruleset y no veo efecto (Docker) | `./rules` no está montado | Usa `docker compose up` (monta el volumen) o reconstruye con `--build` |
| Los hashes de `raw_file_sha256` difieren entre equipos | Git convirtió saltos de línea (CRLF/LF) | Es esperado: el hash 1 es sobre bytes; compara el hash 3 |
| `TestClient` se queja de un cliente HTTP | Entorno incompleto | Recrea el venv e instala solo `requirements.txt` |
