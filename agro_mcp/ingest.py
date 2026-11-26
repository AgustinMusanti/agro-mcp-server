"""Ingesta: lee los JSON de AgroView y construye la base SQLite dimensional.

Uso:
    python -m agro_mcp.ingest [--source RUTA_AGROVIEW] [--db RUTA_DB]

Es idempotente: la base se arma completa en un archivo temporal y reemplaza
atómicamente a la anterior, así un servidor MCP abierto nunca ve una base a medias.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from . import config
from .dictionary import DICTIONARY

log = logging.getLogger("agro_mcp.ingest")

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

# ------------------------------------------------------------ datos de dimensión

PRODUCTOS = [
    ("soja", "Soja", "oleaginosa"),
    ("maiz", "Maíz", "cereal"),
    ("trigo", "Trigo", "cereal"),
    ("girasol", "Girasol", "oleaginosa"),
    ("cebada", "Cebada cervecera", "cereal"),
    ("sorgo", "Sorgo", "cereal"),
    ("soja_derivados", "Harina y aceite de soja", "derivado"),
]

FUENTES = [
    ("magyp-fob", "MAGyP · Precios FOB oficiales", "Ministerio de Agricultura, Ganadería y Pesca", "https://www.magyp.gob.ar/sitio/areas/ss_mercados_agropecuarios/"),
    ("yahoo-cbot", "CBOT vía Yahoo Finance", "CME Group (CBOT), distribuido por Yahoo Finance", "https://finance.yahoo.com"),
    ("bcra", "BCRA · Estadísticas (A 3500)", "Banco Central de la República Argentina", "https://www.bcra.gob.ar"),
    ("magyp-ckan", "MAGyP · Datos abiertos (producción)", "Ministerio de Agricultura, Ganadería y Pesca", "https://datos.magyp.gob.ar"),
    ("decreto-423-2026", "Decreto 423/2026 (retenciones)", "Poder Ejecutivo Nacional", "https://www.boletinoficial.gob.ar"),
    ("bcr-planilla", "BCR · Planilla FOB/FAS", "Bolsa de Comercio de Rosario", "https://www.bcr.com.ar"),
]

MERCADOS = [
    ("fob_oficial", "FOB oficial MAGyP", "Precio FOB oficial por posición arancelaria, embarque más próximo.", "USD/tn", "magyp-fob"),
    ("cbot", "Chicago (CBOT)", "Futuro continuo (front month) convertido a USD/tn.", "USD/tn", "yahoo-cbot"),
]

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

# Archivos fuente, relativos a la raíz de AgroView.
SRC = {
    "fob": "data/cache/historico/fob.json",
    "cbot": "data/cache/historico/cbot.json",
    "a3500": "data/cache/historico/dolar-a3500.json",
    "basis": "data/cache/historico/basis-puerto.json",
    "produccion": "data/cache/produccion-magyp.json",
}


# ------------------------------------------------------------------- lectura


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"No existe el archivo fuente: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def series_to_frame(doc: dict[str, Any]) -> pd.DataFrame:
    """Aplana {series: {clave: [{date, value, ...}]}} a un DataFrame largo.

    Columnas: clave, fecha, value, más las extras que traiga cada punto
    (embarque, contrato).
    """
    frames = []
    for clave, puntos in (doc.get("series") or {}).items():
        if not puntos:
            continue
        df = pd.DataFrame(puntos)
        df.insert(0, "clave", clave)
        frames.append(df)
    if not frames:
        return pd.DataFrame(columns=["clave", "fecha", "value"])
    out = pd.concat(frames, ignore_index=True).rename(columns={"date": "fecha"})
    out["value"] = pd.to_numeric(out["value"], errors="coerce")
    out["fecha"] = pd.to_datetime(out["fecha"], errors="coerce")
    return out


def clean_series(df: pd.DataFrame, name: str) -> pd.DataFrame:
    """Descarta filas inválidas y duplicados por (clave, fecha); conserva el último dato."""
    antes = len(df)
    df = df.dropna(subset=["fecha", "value"])
    df = df.drop_duplicates(subset=["clave", "fecha"], keep="last")
    if len(df) != antes:
        log.warning("%s: se descartaron %d filas inválidas o duplicadas", name, antes - len(df))
    return df.reset_index(drop=True)


def campania_label(inicio: int) -> str:
    return f"{inicio}/{(inicio + 1) % 100:02d}"


def produccion_to_frame(doc: dict[str, Any]) -> pd.DataFrame:
    """Aplana recursos CKAN a (producto, campania_inicio, produccion_tn, es_provisoria)."""
    rows = []
    for recurso in (doc.get("recursos") or {}).values():
        m = re.fullmatch(r"produccion_(\w+?)_t", recurso["campo"])
        if not m:
            raise ValueError(f"Campo de producción inesperado: {recurso['campo']}")
        serie = sorted(recurso["serie"], key=lambda p: int(p["campania"]))
        for i, p in enumerate(serie):
            rows.append(
                {
                    "producto": m.group(1),
                    "campania_inicio": int(p["campania"]),
                    "produccion_tn": float(p["valor"]),
                    "es_provisoria": int(i >= len(serie) - 2),  # las dos últimas campañas
                }
            )
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ dimensiones


def build_dim_fecha(fechas: pd.Series) -> pd.DataFrame:
    """Calendario continuo entre la primera y la última fecha observada."""
    rango = pd.date_range(fechas.min().normalize(), fechas.max().normalize(), freq="D")
    return pd.DataFrame(
        {
            "fecha_id": rango.strftime("%Y%m%d").astype(int),
            "fecha": rango.strftime("%Y-%m-%d"),
            "anio": rango.year,
            "trimestre": rango.quarter,
            "mes": rango.month,
            "nombre_mes": [MESES[m - 1] for m in rango.month],
            "dia": rango.day,
            "dia_semana": rango.day_of_week + 1,
            "nombre_dia_semana": [DIAS[d] for d in rango.day_of_week],
            "es_fin_de_semana": (rango.day_of_week >= 5).astype(int),
        }
    )


def fecha_id(s: pd.Series) -> pd.Series:
    return s.dt.strftime("%Y%m%d").astype(int)


# ------------------------------------------------------------------------ carga


def _insert(con: sqlite3.Connection, table: str, df: pd.DataFrame) -> int:
    cols = list(df.columns)
    sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
    con.executemany(sql, df.astype(object).where(df.notna(), None).itertuples(index=False, name=None))
    return len(df)


def build_database(source_dir: Path, db_path: Path) -> dict[str, int]:
    """Construye la base completa. Devuelve filas cargadas por tabla."""
    docs = {k: _read_json(source_dir / rel) for k, rel in SRC.items()}
    retenciones = _read_json(config.REFERENCE_DIR / "retenciones.json")
    gastos = _read_json(config.REFERENCE_DIR / "gastos_embarque.json")

    producto_id = {codigo: i for i, (codigo, _, _) in enumerate(PRODUCTOS, start=1)}

    fob = clean_series(series_to_frame(docs["fob"]), "fob")
    cbot = clean_series(series_to_frame(docs["cbot"]), "cbot")
    a3500 = clean_series(series_to_frame(docs["a3500"]), "a3500")
    basis = clean_series(series_to_frame(docs["basis"]), "basis-puerto")
    produccion = produccion_to_frame(docs["produccion"])

    desconocidos = (set(fob.clave) | set(cbot.clave) | set(basis.clave) | set(produccion.producto)) - set(producto_id)
    if desconocidos:
        raise ValueError(f"Productos fuera de dim_producto: {sorted(desconocidos)}")

    todas = pd.concat([fob.fecha, cbot.fecha, a3500.fecha, basis.fecha])

    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = db_path.with_suffix(".db.tmp")
    tmp.unlink(missing_ok=True)

    con = sqlite3.connect(tmp)
    counts: dict[str, int] = {}
    try:
        con.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

        counts["dim_fecha"] = _insert(con, "dim_fecha", build_dim_fecha(todas))
        counts["dim_producto"] = _insert(
            con, "dim_producto", pd.DataFrame([(producto_id[c], c, n, t) for c, n, t in PRODUCTOS], columns=["producto_id", "codigo", "nombre", "tipo"])
        )
        fuente_id = {c: i for i, (c, *_rest) in enumerate(FUENTES, start=1)}
        counts["dim_fuente"] = _insert(
            con, "dim_fuente", pd.DataFrame([(fuente_id[c], c, n, o, u) for c, n, o, u in FUENTES], columns=["fuente_id", "codigo", "nombre", "organismo", "url"])
        )
        mercado_id = {c: i for i, (c, *_rest) in enumerate(MERCADOS, start=1)}
        counts["dim_mercado"] = _insert(
            con,
            "dim_mercado",
            pd.DataFrame(
                [(mercado_id[c], c, n, d, u, fuente_id[f]) for c, n, d, u, f in MERCADOS],
                columns=["mercado_id", "codigo", "nombre", "descripcion", "unidad", "fuente_id"],
            ),
        )

        # fact_precio_diario: FOB + CBOT en una sola tabla de hechos.
        fob_f = pd.DataFrame(
            {
                "fecha_id": fecha_id(fob.fecha),
                "producto_id": fob.clave.map(producto_id),
                "mercado_id": mercado_id["fob_oficial"],
                "precio_usd_tn": fob.value,
                "mes_embarque": fob.get("embarque"),
                "contrato": None,
            }
        )
        cbot_f = pd.DataFrame(
            {
                "fecha_id": fecha_id(cbot.fecha),
                "producto_id": cbot.clave.map(producto_id),
                "mercado_id": mercado_id["cbot"],
                "precio_usd_tn": cbot.value,
                "mes_embarque": None,
                "contrato": cbot.get("contrato"),
            }
        )
        counts["fact_precio_diario"] = _insert(con, "fact_precio_diario", pd.concat([fob_f, cbot_f], ignore_index=True))

        counts["fact_basis_puerto"] = _insert(
            con,
            "fact_basis_puerto",
            pd.DataFrame({"fecha_id": fecha_id(basis.fecha), "producto_id": basis.clave.map(producto_id), "basis_usd_tn": basis.value}),
        )
        counts["fact_tipo_cambio"] = _insert(
            con, "fact_tipo_cambio", pd.DataFrame({"fecha_id": fecha_id(a3500.fecha), "a3500_ars_usd": a3500.value})
        )

        prod = produccion.assign(
            producto_id=produccion.producto.map(producto_id),
            campania=produccion.campania_inicio.map(campania_label),
        )[["campania_inicio", "producto_id", "campania", "produccion_tn", "es_provisoria"]]
        counts["fact_produccion"] = _insert(con, "fact_produccion", prod)

        ret = pd.DataFrame(
            [
                (
                    producto_id[i["producto"]], i["item"], i["actual"], i["dic2027"], i["dic2028"],
                    int(i["aprox2027"]), int(i["aprox2028"]), retenciones["norma"], retenciones["vigente_desde_mes"],
                )
                for i in retenciones["items"]
            ],
            columns=[
                "producto_id", "item", "alicuota_actual_pct", "alicuota_dic2027_pct", "alicuota_dic2028_pct",
                "dic2027_aproximada", "dic2028_aproximada", "norma", "vigente_desde_mes",
            ],
        )
        counts["ref_retenciones"] = _insert(con, "ref_retenciones", ret)

        counts["ref_gastos_embarque"] = _insert(
            con,
            "ref_gastos_embarque",
            pd.DataFrame(
                [(producto_id[p], v["usd_tn"], v["referencia"]) for p, v in gastos["items"].items()],
                columns=["producto_id", "usd_tn", "referencia"],
            ),
        )

        dic_rows = [(obj, col, desc) for obj, cols in DICTIONARY.items() for col, desc in cols.items()]
        con.executemany("INSERT INTO meta_diccionario (objeto, columna, descripcion) VALUES (?, ?, ?)", dic_rows)
        counts["meta_diccionario"] = len(dic_rows)

        meta = {
            "construida_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "origen": str(source_dir),
            "fecha_min": str(todas.min().date()),
            "fecha_max": str(todas.max().date()),
            **{f"filas_{t}": str(n) for t, n in counts.items()},
        }
        con.executemany("INSERT INTO meta_ingesta (clave, valor) VALUES (?, ?)", meta.items())

        check_integrity(con)
        con.commit()
    except BaseException:
        con.close()
        tmp.unlink(missing_ok=True)
        raise
    con.close()
    os.replace(tmp, db_path)
    return counts


def check_integrity(con: sqlite3.Connection) -> None:
    """Falla si hay claves foráneas rotas o tablas de hechos vacías."""
    roto = con.execute("PRAGMA foreign_key_check").fetchall()
    if roto:
        raise RuntimeError(f"Claves foráneas rotas: {roto[:5]}")
    for tabla in ("fact_precio_diario", "fact_basis_puerto", "fact_tipo_cambio", "fact_produccion"):
        if con.execute(f"SELECT COUNT(*) FROM {tabla}").fetchone()[0] == 0:
            raise RuntimeError(f"La tabla {tabla} quedó vacía")


# -------------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Construye la base SQLite de agro desde los JSON de AgroView.")
    parser.add_argument("--source", type=Path, default=config.DEFAULT_SOURCE_DIR, help="Raíz del repo AgroView (default: $AGROVIEW_DIR o ../portal-agro)")
    parser.add_argument("--db", type=Path, default=config.DB_PATH, help="Ruta de la base de salida (default: data/agro.db)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    log.info("Origen: %s", args.source)
    try:
        counts = build_database(args.source, args.db)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        log.error("%s", exc)
        return 1
    for tabla, n in counts.items():
        log.info("%-22s %7d filas", tabla, n)
    log.info("Base lista: %s", args.db)
    return 0


if __name__ == "__main__":
    sys.exit(main())
