"""Fixtures: una mini fuente AgroView sintética (sin datos reales de mercado) y la base construida con ella."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agro_mcp.ingest import SRC, build_database


def _series(**claves):
    return {"series": {k: v for k, v in claves.items()}}


@pytest.fixture()
def fake_source(tmp_path: Path) -> Path:
    docs = {
        "fob": _series(
            soja=[{"date": "2024-01-02", "value": 450, "embarque": "2024-01"}, {"date": "2024-01-03", "value": 455, "embarque": "2024-01"}],
            girasol=[{"date": "2024-01-02", "value": 580, "embarque": "2024-01"}],
        ),
        "cbot": _series(
            soja=[{"date": "2024-01-02", "value": 400.0}, {"date": "2024-01-03", "value": 410.0, "contrato": "2024-03"}, {"date": "2024-01-03", "value": 411.0, "contrato": "2024-03"}],
        ),
        "a3500": _series(a3500=[{"date": "2024-01-02", "value": 800.5}, {"date": "2024-01-03", "value": 805.0}]),
        "basis": _series(soja=[{"date": "2024-01-02", "value": 50.0}, {"date": "2024-01-03", "value": 45.0}]),
        "produccion": {
            "recursos": {
                "r1": {"campo": "produccion_soja_t", "serie": [{"campania": str(y), "valor": 40_000_000 + y} for y in range(2020, 2025)]},
            }
        },
    }
    for key, doc in docs.items():
        path = tmp_path / SRC[key]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc), encoding="utf-8")
    return tmp_path


@pytest.fixture()
def db_path(fake_source: Path, tmp_path: Path) -> Path:
    path = tmp_path / "out" / "agro.db"
    build_database(fake_source, path)
    return path
