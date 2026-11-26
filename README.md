# agro-mcp-server

Servidor [MCP](https://modelcontextprotocol.io) que expone una base SQLite con datos agropecuarios argentinos para que Claude Desktop responda preguntas en lenguaje natural sobre el agro: precios FOB y Chicago, basis, dólar, producción por campaña y retenciones.

> "¿Cómo evolucionó el basis de la soja en el último año?" · "¿Cuánto bajan las retenciones del maíz hasta 2028?" · "¿Qué producción de soja hubo en las últimas 5 campañas?"

Los datos vienen de [AgroView](https://agroview-ar.vercel.app), un dashboard del agro argentino del mismo autor, que guarda sus series como JSON. Este proyecto los transforma en un **modelo dimensional** pensado para consultas analíticas y los publica mediante cuatro *tools* MCP de solo lectura.

## Qué datos incluye

| Dato | Cobertura | Fuente |
|---|---|---|
| Precio FOB oficial: soja, maíz, trigo, girasol, cebada, sorgo (USD/tn) | nov-2021 → hoy, diario | MAGyP |
| Chicago (CBOT, futuro continuo): soja, maíz, trigo (USD/tn) | nov-2021 → hoy, diario | CME vía Yahoo Finance |
| Basis puerto (FOB − Chicago): soja, maíz, trigo | nov-2021 → hoy, diario | calculado en AgroView |
| Dólar mayorista A3500 | nov-2021 → hoy, días hábiles | BCRA |
| Producción por campaña: soja, maíz, trigo | 15 campañas | MAGyP, datos abiertos |
| Retenciones vigentes y previstas 2027/2028 | Decreto 423/2026 | Boletín Oficial |
| Gastos de embarque (supuesto, validado con BCR) | por grano | BCR |

Quedaron fuera a propósito (v2): fertilizantes, gasoil, hacienda, FAS oficial/teórico y A3 (historia todavía corta) y las fuentes en vivo (clima, ENSO, BCRA, DolarAPI), para que la base sea **reproducible y no dependa de APIs externas**.

## Arquitectura

```
 AgroView (JSON)            agro_mcp.ingest              SQLite (estrella)          agro_mcp.server
 data/cache/*.json  ──►  pandas: limpieza, dedup,  ──►  data/agro.db  ──►  4 tools MCP  ──►  Claude Desktop
 + data/reference/       claves surrogate, checks       (build atómico)    (solo lectura)       (stdio)
```

```
agro-mcp-server/
├── agro_mcp/
│   ├── schema.sql        # DDL: dimensiones, hechos, referencia, vistas, índices
│   ├── dictionary.py     # descripciones de tablas/columnas -> meta_diccionario
│   ├── ingest.py         # ETL con pandas (CLI)
│   ├── db.py             # acceso read-only + defensas para SQL de un LLM
│   ├── server.py         # MCP server (tools)
│   └── config.py         # rutas y límites (variables de entorno)
├── data/reference/       # retenciones y gastos de embarque (tablas chicas, versionadas)
├── tests/                # pytest con una fuente sintética
├── server.py             # entrypoint para Claude Desktop
└── claude_desktop_config.example.json
```

### Modelo de datos

```
dim_fecha ──┐                     ┌── dim_producto ──┬── fact_produccion
            ├── fact_precio_diario ┤                  ├── ref_retenciones
dim_mercado ┘   (fecha×producto×   └── fact_basis_puerto   └── ref_gastos_embarque
   │             mercado)
dim_fuente      fact_tipo_cambio ── dim_fecha
```

- **Hechos**: `fact_precio_diario` (FOB y CBOT en una sola tabla; el mercado es una dimensión), `fact_basis_puerto`, `fact_tipo_cambio`, `fact_produccion`.
- **Dimensiones**: `dim_fecha` (calendario continuo con año, trimestre, mes, día de semana), `dim_producto`, `dim_mercado`, `dim_fuente`.
- **Referencia**: `ref_retenciones`, `ref_gastos_embarque`.
- **Vistas** (la interfaz recomendada, con los joins resueltos): `v_precio_diario`, `v_fob_vs_cbot`, `v_fob_en_pesos`, `v_precio_mensual`, `v_produccion`, `v_retenciones`.
- **Metadata**: `meta_diccionario` (unidades y semántica de cada columna, que lee `describe_table`) y `meta_ingesta` (cuándo y desde dónde se construyó).

Decisiones de diseño: claves surrogate enteras, tablas de hechos `WITHOUT ROWID` con la PK natural, `PRAGMA foreign_key_check` al final de la ingesta, y construcción en un archivo temporal que reemplaza atómicamente a la base (un servidor abierto nunca ve una base a medias, y una ingesta fallida deja la anterior intacta).

### Tools MCP

| Tool | Qué hace |
|---|---|
| `list_tables` | Tablas y vistas con descripción y cantidad de filas. Punto de partida. |
| `describe_table(table)` | Columnas, tipos, claves, foreign keys y la descripción/unidad de cada columna. |
| `get_sample_rows(table, limit=5)` | Filas de ejemplo (máx. 50) para ver el formato real. |
| `query_db(sql)` | Ejecuta un `SELECT` / `WITH … SELECT`. Devuelve columnas, filas y si se truncó. |

El servidor además envía `instructions` al cliente con el contenido de la base, las vistas recomendadas y las trampas de los datos (CBOT continuo, campañas provisorias, sin datos en feriados).

### Seguridad de `query_db`

El SQL lo escribe un LLM, así que hay varias capas independientes:

1. Conexión abierta con `mode=ro` y `PRAGMA query_only = ON`.
2. *Authorizer* de SQLite: solo permite `SELECT`, lecturas y funciones. Un `DELETE` escondido dentro de un `WITH` también falla.
3. Un solo statement por consulta (no se pueden encadenar con `;`).
4. Tope de filas (500 por defecto) y tiempo máximo de ejecución (10 s) con *progress handler*.
5. Los nombres de tabla de `describe_table` y `get_sample_rows` se validan contra `sqlite_master`, nunca se interpolan tal cual.

Los errores vuelven como `{"error": "..."}` legibles para el modelo, no como excepciones.

## Setup

Requisitos: Python 3.10+ y el repo de AgroView clonado (de ahí salen los datos).

```powershell
git clone <este-repo> agro-mcp-server
cd agro-mcp-server
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt

# Construir la base (por defecto lee ..\portal-agro)
.venv\Scripts\python -m agro_mcp.ingest --source C:\ruta\a\portal-agro
```

Otras variables opcionales: `AGROVIEW_DIR` (origen de datos), `AGRO_DB_PATH` (ubicación de la base), `AGRO_MAX_ROWS` y `AGRO_QUERY_TIMEOUT_S`.

Para actualizar los datos, volvé a correr la ingesta (idempotente) y reiniciá Claude Desktop.

### Configurar Claude Desktop

Editá `%APPDATA%\Claude\claude_desktop_config.json` (en el menú: *Settings → Developer → Edit Config*) y agregá, con tus rutas:

```json
{
  "mcpServers": {
    "agro-argentina": {
      "command": "C:\\RUTA\\A\\agro-mcp-server\\.venv\\Scripts\\python.exe",
      "args": ["C:\\RUTA\\A\\agro-mcp-server\\server.py"]
    }
  }
}
```

Reiniciá Claude Desktop por completo (cerrarlo desde la bandeja del sistema). Deberían aparecer las cuatro tools de `agro-argentina`. Los logs del servidor quedan en `%APPDATA%\Claude\logs\mcp-server-agro-argentina.log`.

En macOS/Linux la ruta del intérprete es `.venv/bin/python` y el config está en `~/Library/Application Support/Claude/`.

### Probarlo sin Claude Desktop

```powershell
.venv\Scripts\python -m pytest -q                      # tests
npx @modelcontextprotocol/inspector .venv\Scripts\python.exe server.py   # inspector interactivo
```

## Ejemplos de preguntas y consultas

Preguntas que podés hacerle a Claude (él decide qué SQL correr):

- *"¿Cuál fue el precio FOB promedio de la soja por año y cuánto pagó de más sobre Chicago?"*
- *"¿En qué mes del año suele estar más caro el maíz FOB?"*
- *"Si hoy exporto trigo, ¿cuánto me queda después de retenciones y gastos de embarque?"*
- *"¿Qué cultivos tienen la mayor baja de retenciones hasta 2028?"*
- *"¿Cuánto produjo Argentina de maíz en las últimas 5 campañas?"*

Y el SQL equivalente:

```sql
-- FOB vs Chicago promedio anual de soja
SELECT anio, ROUND(AVG(fob_usd_tn),1) AS fob_prom, ROUND(AVG(cbot_usd_tn),1) AS cbot_prom
FROM v_fob_vs_cbot WHERE producto = 'soja' GROUP BY anio ORDER BY anio;

-- Basis promedio del último año por grano
SELECT producto, ROUND(AVG(basis_usd_tn),1) AS basis_prom
FROM v_fob_vs_cbot
WHERE fecha >= date((SELECT MAX(fecha) FROM v_fob_vs_cbot), '-1 year') AND basis_usd_tn IS NOT NULL
GROUP BY producto;

-- Estacionalidad del FOB de soja
SELECT mes, ROUND(AVG(precio_promedio_usd_tn),1) AS prom
FROM v_precio_mensual WHERE producto = 'soja' AND mercado = 'fob_oficial'
GROUP BY mes ORDER BY mes;

-- Variación interanual del FOB del trigo (window function)
WITH p AS (
  SELECT anio, AVG(precio_usd_tn) AS a FROM v_precio_diario
  WHERE producto = 'trigo' AND mercado = 'fob_oficial' GROUP BY anio)
SELECT anio, ROUND(a,1) AS prom, ROUND((a / LAG(a) OVER (ORDER BY anio) - 1) * 100, 1) AS var_pct FROM p;

-- FAS estimado hoy: FOB × (1 − retención) − gastos de embarque
SELECT v.producto, v.fob_usd_tn, r.alicuota_actual_pct, g.usd_tn AS gastos,
       ROUND(v.fob_usd_tn * (1 - r.alicuota_actual_pct/100) - g.usd_tn, 1) AS fas_estimado
FROM v_fob_vs_cbot v
JOIN dim_producto p ON p.codigo = v.producto
JOIN ref_retenciones r ON r.producto_id = p.producto_id
JOIN ref_gastos_embarque g ON g.producto_id = p.producto_id
WHERE v.fecha = (SELECT MAX(fecha) FROM v_fob_vs_cbot);

-- Baja de retenciones hasta 2028
SELECT producto, alicuota_actual_pct, alicuota_dic2028_pct,
       ROUND(alicuota_actual_pct - alicuota_dic2028_pct, 1) AS baja_pp
FROM v_retenciones ORDER BY baja_pp DESC;

-- Producción de soja y maíz por campaña
SELECT campania, producto, produccion_mt, es_provisoria
FROM v_produccion WHERE producto IN ('soja','maiz') ORDER BY campania_inicio DESC, producto;
```

## Cosas a tener en cuenta sobre los datos

- Sin precios en fines de semana ni feriados. `dim_fecha` es un calendario continuo, así que un `LEFT JOIN` contra él muestra los huecos.
- **CBOT es un futuro continuo**: los cambios de contrato generan saltos que no son movimientos de precio.
- Girasol, cebada y sorgo no cotizan en Chicago: no tienen CBOT ni basis (aparecen con `NULL` en `v_fob_vs_cbot`).
- Las dos últimas campañas de producción son provisorias (`es_provisoria = 1`).
- Los gastos de embarque son un supuesto, no un dato publicado a diario; las retenciones 2027/2028 marcadas como aproximadas son estimaciones del cronograma.
- **Licencia de los datos**: la base no se versiona en el repo porque incluye series de CBOT vía Yahoo Finance, con términos de redistribución restrictivos. Cada usuario la genera localmente con la ingesta.

## Roadmap (v2)

Fertilizantes (World Bank e IF), gasoil, hacienda y relación novillo/maíz, FAS oficial y A3 cuando acumulen historia, y una ingesta opcional de clima/ENSO.

## Autor

Agustín Musanti · [LinkedIn](https://www.linkedin.com/in/agustinmusanti/)
