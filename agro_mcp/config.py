"""Rutas y límites configurables por variables de entorno."""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Base SQLite que construye la ingesta y consulta el servidor.
DB_PATH = Path(os.environ.get("AGRO_DB_PATH", PROJECT_ROOT / "data" / "agro.db"))

# Repo AgroView con los JSON fuente (data/cache/...).
DEFAULT_SOURCE_DIR = Path(os.environ.get("AGROVIEW_DIR", PROJECT_ROOT.parent / "portal-agro"))

# Tablas de referencia versionadas en este repo (retenciones, gastos de embarque).
REFERENCE_DIR = PROJECT_ROOT / "data" / "reference"

# Límites de seguridad de query_db.
MAX_ROWS = int(os.environ.get("AGRO_MAX_ROWS", "500"))
QUERY_TIMEOUT_S = float(os.environ.get("AGRO_QUERY_TIMEOUT_S", "10"))
