-- Modelo dimensional (estrella) de datos agropecuarios argentinos.
-- Convenciones: tablas dim_* (dimensiones), fact_* (hechos), ref_* (referencia
-- chica), meta_* (metadata). Las vistas v_* son la interfaz recomendada para
-- consultar: ya traen los joins resueltos.

PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------- dimensiones

CREATE TABLE dim_fecha (
    fecha_id            INTEGER PRIMARY KEY,          -- yyyymmdd
    fecha               TEXT    NOT NULL UNIQUE,      -- ISO yyyy-mm-dd
    anio                INTEGER NOT NULL,
    trimestre           INTEGER NOT NULL,
    mes                 INTEGER NOT NULL,
    nombre_mes          TEXT    NOT NULL,
    dia                 INTEGER NOT NULL,
    dia_semana          INTEGER NOT NULL,             -- 1 = lunes ... 7 = domingo
    nombre_dia_semana   TEXT    NOT NULL,
    es_fin_de_semana    INTEGER NOT NULL CHECK (es_fin_de_semana IN (0, 1))
);

CREATE TABLE dim_producto (
    producto_id INTEGER PRIMARY KEY,
    codigo      TEXT NOT NULL UNIQUE,                 -- soja, maiz, trigo, ...
    nombre      TEXT NOT NULL,
    tipo        TEXT NOT NULL CHECK (tipo IN ('oleaginosa', 'cereal', 'derivado'))
);

CREATE TABLE dim_fuente (
    fuente_id INTEGER PRIMARY KEY,
    codigo    TEXT NOT NULL UNIQUE,
    nombre    TEXT NOT NULL,
    organismo TEXT NOT NULL,
    url       TEXT
);

CREATE TABLE dim_mercado (
    mercado_id  INTEGER PRIMARY KEY,
    codigo      TEXT NOT NULL UNIQUE,                 -- fob_oficial, cbot
    nombre      TEXT NOT NULL,
    descripcion TEXT NOT NULL,
    unidad      TEXT NOT NULL,
    fuente_id   INTEGER NOT NULL REFERENCES dim_fuente (fuente_id)
);

-- --------------------------------------------------------------------- hechos

-- Grano: un precio por fecha x producto x mercado.
CREATE TABLE fact_precio_diario (
    fecha_id      INTEGER NOT NULL REFERENCES dim_fecha (fecha_id),
    producto_id   INTEGER NOT NULL REFERENCES dim_producto (producto_id),
    mercado_id    INTEGER NOT NULL REFERENCES dim_mercado (mercado_id),
    precio_usd_tn REAL    NOT NULL,
    mes_embarque  TEXT,                               -- yyyy-mm (solo FOB oficial)
    contrato      TEXT,                               -- yyyy-mm (solo CBOT reciente)
    PRIMARY KEY (fecha_id, producto_id, mercado_id)
) WITHOUT ROWID;

-- Basis puerto = FOB oficial - Chicago de la misma fecha (precalculado en la fuente).
CREATE TABLE fact_basis_puerto (
    fecha_id       INTEGER NOT NULL REFERENCES dim_fecha (fecha_id),
    producto_id    INTEGER NOT NULL REFERENCES dim_producto (producto_id),
    basis_usd_tn   REAL    NOT NULL,
    PRIMARY KEY (fecha_id, producto_id)
) WITHOUT ROWID;

-- Dólar mayorista de referencia (BCRA, Comunicación A 3500).
CREATE TABLE fact_tipo_cambio (
    fecha_id      INTEGER PRIMARY KEY REFERENCES dim_fecha (fecha_id),
    a3500_ars_usd REAL NOT NULL
);

-- Producción anual por campaña (MAGyP, datos abiertos).
CREATE TABLE fact_produccion (
    campania_inicio INTEGER NOT NULL,                 -- 2024 = campaña 2024/25
    producto_id     INTEGER NOT NULL REFERENCES dim_producto (producto_id),
    campania        TEXT    NOT NULL,                 -- '2024/25'
    produccion_tn   REAL    NOT NULL,
    es_provisoria   INTEGER NOT NULL CHECK (es_provisoria IN (0, 1)),
    PRIMARY KEY (campania_inicio, producto_id)
) WITHOUT ROWID;

-- ----------------------------------------------------------------- referencia

-- Derechos de exportación (Decreto 423/2026).
CREATE TABLE ref_retenciones (
    retencion_id         INTEGER PRIMARY KEY,
    producto_id          INTEGER NOT NULL REFERENCES dim_producto (producto_id),
    item                 TEXT    NOT NULL,            -- como figura en la norma
    alicuota_actual_pct  REAL    NOT NULL,
    alicuota_dic2027_pct REAL    NOT NULL,
    alicuota_dic2028_pct REAL    NOT NULL,
    dic2027_aproximada   INTEGER NOT NULL CHECK (dic2027_aproximada IN (0, 1)),
    dic2028_aproximada   INTEGER NOT NULL CHECK (dic2028_aproximada IN (0, 1)),
    norma                TEXT    NOT NULL,
    alicuotas_al_mes     TEXT    NOT NULL             -- yyyy-mm de corte del snapshot (NO la fecha de entrada en vigencia)
);

-- Gastos de embarque supuestos (se descuentan del FOB para estimar el FAS).
CREATE TABLE ref_gastos_embarque (
    producto_id  INTEGER PRIMARY KEY REFERENCES dim_producto (producto_id),
    usd_tn       REAL NOT NULL,
    referencia   TEXT NOT NULL CHECK (referencia IN ('BCR', 'default'))
);

-- ------------------------------------------------------------------- metadata

CREATE TABLE meta_diccionario (
    objeto      TEXT NOT NULL,                        -- tabla o vista
    columna     TEXT NOT NULL DEFAULT '',             -- '' = descripción del objeto
    descripcion TEXT NOT NULL,
    PRIMARY KEY (objeto, columna)
);

CREATE TABLE meta_ingesta (
    clave TEXT PRIMARY KEY,
    valor TEXT NOT NULL
);

-- -------------------------------------------------------------------- índices
-- Las PK ya cubren (fecha, producto, mercado); estos cubren los otros ejes de filtro.

CREATE INDEX ix_precio_producto_mercado ON fact_precio_diario (producto_id, mercado_id, fecha_id);
CREATE INDEX ix_basis_producto          ON fact_basis_puerto  (producto_id, fecha_id);

-- --------------------------------------------------------------------- vistas

CREATE VIEW v_precio_diario AS
SELECT f.fecha, f.anio, f.mes, p.codigo AS producto, p.nombre AS producto_nombre,
       m.codigo AS mercado, pd.precio_usd_tn, pd.mes_embarque, pd.contrato
FROM fact_precio_diario pd
JOIN dim_fecha    f ON f.fecha_id    = pd.fecha_id
JOIN dim_producto p ON p.producto_id = pd.producto_id
JOIN dim_mercado  m ON m.mercado_id  = pd.mercado_id;

-- FOB y Chicago lado a lado, mismo día, más el basis publicado y el dólar.
CREATE VIEW v_fob_vs_cbot AS
SELECT f.fecha, f.anio, f.mes, p.codigo AS producto,
       fob.precio_usd_tn  AS fob_usd_tn,
       cbot.precio_usd_tn AS cbot_usd_tn,
       b.basis_usd_tn,
       tc.a3500_ars_usd
FROM fact_precio_diario fob
JOIN dim_mercado mf  ON mf.mercado_id = fob.mercado_id AND mf.codigo = 'fob_oficial'
JOIN dim_fecha f     ON f.fecha_id = fob.fecha_id
JOIN dim_producto p  ON p.producto_id = fob.producto_id
LEFT JOIN dim_mercado mc        ON mc.codigo = 'cbot'
LEFT JOIN fact_precio_diario cbot ON cbot.fecha_id = fob.fecha_id AND cbot.producto_id = fob.producto_id
                                 AND cbot.mercado_id = mc.mercado_id
LEFT JOIN fact_basis_puerto b   ON b.fecha_id = fob.fecha_id AND b.producto_id = fob.producto_id
LEFT JOIN fact_tipo_cambio tc   ON tc.fecha_id = fob.fecha_id;

-- FOB oficial convertido a pesos con el A3500 del mismo día.
CREATE VIEW v_fob_en_pesos AS
SELECT fecha, producto, fob_usd_tn, a3500_ars_usd,
       ROUND(fob_usd_tn * a3500_ars_usd, 0) AS fob_ars_tn
FROM v_fob_vs_cbot
WHERE a3500_ars_usd IS NOT NULL;

-- Promedios mensuales por producto y mercado (para tendencias y estacionalidad).
CREATE VIEW v_precio_mensual AS
SELECT anio, mes, producto, mercado,
       ROUND(AVG(precio_usd_tn), 2) AS precio_promedio_usd_tn,
       ROUND(MIN(precio_usd_tn), 2) AS precio_min_usd_tn,
       ROUND(MAX(precio_usd_tn), 2) AS precio_max_usd_tn,
       COUNT(*)                     AS dias
FROM v_precio_diario
GROUP BY anio, mes, producto, mercado;

CREATE VIEW v_produccion AS
SELECT fp.campania, fp.campania_inicio, p.codigo AS producto, p.nombre AS producto_nombre,
       fp.produccion_tn, ROUND(fp.produccion_tn / 1e6, 2) AS produccion_mt, fp.es_provisoria
FROM fact_produccion fp
JOIN dim_producto p ON p.producto_id = fp.producto_id;

CREATE VIEW v_retenciones AS
SELECT p.codigo AS producto, r.item, r.alicuota_actual_pct, r.alicuota_dic2027_pct,
       r.alicuota_dic2028_pct, r.dic2027_aproximada, r.dic2028_aproximada,
       r.norma, r.alicuotas_al_mes
FROM ref_retenciones r
JOIN dim_producto p ON p.producto_id = r.producto_id;
