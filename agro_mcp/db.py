"""Acceso de solo lectura a la base SQLite, con defensas para SQL escrito por un LLM.

Capas de protección (cualquiera alcanza por sí sola):
  1. La conexión se abre en modo `mode=ro` (el archivo no se puede modificar).
  2. `PRAGMA query_only = ON`.
  3. Un authorizer de SQLite que solo permite SELECT, lecturas y funciones.
  4. Un solo statement por consulta, tope de filas y tiempo máximo de ejecución.
"""

from __future__ import annotations

import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from . import config


class QueryError(Exception):
    """Error de consulta con mensaje apto para devolver al modelo."""


_ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
# Espacios y comentarios (-- hasta fin de línea, /* ... */) al comienzo de la consulta.
_LEADING_COMMENTS = re.compile(r"^(?:\s+|--[^\n]*(?:\n|$)|/\*.*?\*/)+", re.DOTALL)
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _authorizer(action: int, *_args: Any) -> int:
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = Path(db_path or config.DB_PATH)
    if not path.is_file():
        raise QueryError(
            f"No existe la base de datos en {path}. Ejecutá la ingesta primero: python -m agro_mcp.ingest"
        )
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only = ON")
    return con


def run_query(
    sql: str,
    *,
    max_rows: int | None = None,
    timeout_s: float | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Ejecuta un SELECT (o WITH ... SELECT) y devuelve columnas, filas y si se truncó."""
    max_rows = max_rows or config.MAX_ROWS
    timeout_s = timeout_s or config.QUERY_TIMEOUT_S

    sql = sql.strip().rstrip(";").strip()
    # Los comentarios iniciales son válidos en SQL (los LLM los agregan seguido):
    # se ignoran solo para decidir si la consulta empieza con SELECT/WITH.
    body = _LEADING_COMMENTS.sub("", sql, count=1)
    if not body:
        raise QueryError("La consulta está vacía.")
    if not re.match(r"(?i)(select|with)\b", body):
        raise QueryError("Solo se permiten consultas SELECT (o WITH ... SELECT).")

    with closing(connect(db_path)) as con:
        con.set_authorizer(_authorizer)
        deadline = time.monotonic() + timeout_s
        # Se invoca cada 10.000 instrucciones de la VM; devolver 1 aborta la consulta.
        con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
        try:
            cur = con.execute(sql)
            columns = [d[0] for d in cur.description] if cur.description else []
            fetched = cur.fetchmany(max_rows + 1)
        except sqlite3.Warning as exc:  # más de un statement
            raise QueryError("Se permite un solo statement por consulta.") from exc
        except sqlite3.DatabaseError as exc:
            msg = str(exc)
            if "interrupted" in msg:
                raise QueryError(f"La consulta superó el tiempo máximo de {timeout_s:g}s. Agregá filtros o agregaciones.") from exc
            if "not authorized" in msg:
                raise QueryError("Operación no permitida: la base es de solo lectura.") from exc
            raise QueryError(f"Error de SQL: {msg}") from exc

    truncated = len(fetched) > max_rows
    rows = [list(r) for r in fetched[:max_rows]]
    return {"columns": columns, "rows": rows, "row_count": len(rows), "truncated": truncated, "max_rows": max_rows}


# ------------------------------------------------------------------ introspección


def list_objects(db_path: Path | None = None) -> list[dict[str, Any]]:
    """Tablas y vistas con descripción y cantidad de filas."""
    with closing(connect(db_path)) as con:
        objs = con.execute(
            "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' ORDER BY type DESC, name"
        ).fetchall()
        desc = {r["objeto"]: r["descripcion"] for r in con.execute("SELECT objeto, descripcion FROM meta_diccionario WHERE columna = ''")}
        return [
            {
                "name": o["name"],
                "type": o["type"],
                "rows": con.execute(f'SELECT COUNT(*) FROM "{o["name"]}"').fetchone()[0],
                "description": desc.get(o["name"], ""),
            }
            for o in objs
        ]


def _resolve(con: sqlite3.Connection, name: str) -> tuple[str, str]:
    """Valida el nombre contra sqlite_master (nunca interpola texto libre en SQL)."""
    if not _IDENT.match(name or ""):
        raise QueryError(f"Nombre de tabla inválido: {name!r}")
    row = con.execute("SELECT name, type FROM sqlite_master WHERE name = ? AND type IN ('table', 'view')", (name,)).fetchone()
    if row is None:
        disponibles = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') ORDER BY name")]
        raise QueryError(f"No existe la tabla o vista {name!r}. Disponibles: {', '.join(disponibles)}")
    return row["name"], row["type"]


def describe(name: str, db_path: Path | None = None) -> dict[str, Any]:
    with closing(connect(db_path)) as con:
        name, kind = _resolve(con, name)
        col_docs = {r["columna"]: r["descripcion"] for r in con.execute("SELECT columna, descripcion FROM meta_diccionario WHERE objeto = ?", (name,))}
        columns = [
            {
                "name": c["name"],
                "type": c["type"],
                "nullable": not c["notnull"] and not c["pk"],
                "primary_key": bool(c["pk"]),
                "description": col_docs.get(c["name"], ""),
            }
            for c in con.execute(f'PRAGMA table_info("{name}")')
        ]
        fks = [
            {"column": f["from"], "references": f'{f["table"]}.{f["to"]}'}
            for f in con.execute(f'PRAGMA foreign_key_list("{name}")')
        ]
        return {
            "name": name,
            "type": kind,
            "description": col_docs.get("", ""),
            "rows": con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0],
            "columns": columns,
            "foreign_keys": fks,
        }


def sample_rows(name: str, limit: int = 5, db_path: Path | None = None) -> dict[str, Any]:
    limit = max(1, min(int(limit), 50))
    with closing(connect(db_path)) as con:
        name, _ = _resolve(con, name)
        cur = con.execute(f'SELECT * FROM "{name}" LIMIT ?', (limit,))
        columns = [d[0] for d in cur.description]
        rows = [list(r) for r in cur.fetchall()]
    return {"table": name, "columns": columns, "rows": rows, "row_count": len(rows)}
