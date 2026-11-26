"""Servidor MCP (stdio) que expone la base agropecuaria a Claude Desktop."""

from __future__ import annotations

import logging
import sys
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from . import __version__, db

# stdout es el canal del protocolo MCP: los logs van siempre a stderr.
logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("agro_mcp")

INSTRUCTIONS = """\
Base analítica de datos del agro argentino (modelo dimensional en SQLite, solo lectura).

Contenido:
- Precios diarios en USD/tn (nov-2021 a la fecha) de soja, maíz, trigo, girasol, cebada y sorgo en dos mercados:
  'fob_oficial' (puerto argentino, MAGyP) y 'cbot' (Chicago; solo soja, maíz y trigo).
- Basis puerto (FOB oficial - Chicago), dólar mayorista A3500, producción por campaña
  (soja, maíz, trigo; 15 campañas), retenciones (Decreto 423/2026) y gastos de embarque.

Cómo trabajar:
1. Empezá con list_tables y describe_table: hay un diccionario con unidades y semántica de cada columna.
2. Preferí las vistas v_* (joins ya resueltos): v_precio_diario, v_fob_vs_cbot, v_fob_en_pesos,
   v_precio_mensual, v_produccion, v_retenciones.
3. Usá query_db con SQL de SQLite (solo SELECT). Agregá y filtrá en SQL en lugar de traer miles de filas.
4. No hay datos en fines de semana ni feriados. El CBOT es un futuro continuo: los cambios de contrato
   generan saltos que no son movimientos de precio. Las dos últimas campañas de producción son provisorias.
5. Citá siempre la fuente y la fecha del dato en tus respuestas (meta_ingesta indica cuándo se construyó la base).
"""

mcp = MCPServer("agro-argentina", instructions=INSTRUCTIONS, version=__version__)
_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def _safe(fn, *args, **kwargs) -> dict[str, Any]:
    """Convierte errores de consulta en un resultado legible para el modelo (no en un crash)."""
    try:
        return fn(*args, **kwargs)
    except db.QueryError as exc:
        return {"error": str(exc)}


@mcp.tool(annotations=_READ_ONLY)
def query_db(sql: str) -> dict[str, Any]:
    """Ejecuta una consulta SQL de solo lectura (SELECT o WITH ... SELECT) sobre la base agro.

    Devuelve columnas, filas, row_count y truncated (true si se cortó en max_rows).
    Los precios están en USD/tn salvo indicación. Preferí las vistas v_* y agregá en SQL.
    Ejemplo: SELECT anio, ROUND(AVG(fob_usd_tn),1) FROM v_fob_vs_cbot WHERE producto='soja' GROUP BY anio
    """
    return _safe(db.run_query, sql)


@mcp.tool(annotations=_READ_ONLY)
def list_tables() -> dict[str, Any]:
    """Lista las tablas y vistas disponibles, con descripción y cantidad de filas.

    Es el punto de partida para explorar la base.
    """
    return _safe(lambda: {"objects": db.list_objects()})


@mcp.tool(annotations=_READ_ONLY)
def describe_table(table: str) -> dict[str, Any]:
    """Describe una tabla o vista: columnas, tipos, claves, descripciones y unidades.

    Args:
        table: nombre exacto de la tabla o vista (por ejemplo 'fact_precio_diario' o 'v_fob_vs_cbot').
    """
    return _safe(db.describe, table)


@mcp.tool(annotations=_READ_ONLY)
def get_sample_rows(table: str, limit: int = 5) -> dict[str, Any]:
    """Devuelve filas de ejemplo de una tabla o vista para ver el formato real de los datos.

    Args:
        table: nombre exacto de la tabla o vista.
        limit: cantidad de filas (1 a 50, por defecto 5).
    """
    return _safe(db.sample_rows, table, limit)


def main() -> None:
    log.info("agro-mcp-server %s, base: %s", __version__, db.config.DB_PATH)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
