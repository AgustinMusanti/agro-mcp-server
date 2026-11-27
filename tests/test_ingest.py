import sqlite3

import pytest

from agro_mcp.ingest import build_database, campania_label


def q(path, sql):
    with sqlite3.connect(path) as con:
        return con.execute(sql).fetchall()


def test_campania_label():
    assert campania_label(2024) == "2024/25"
    assert campania_label(1999) == "1999/00"


def test_row_counts_and_dedup(db_path):
    # soja FOB: 2 + girasol: 1 + soja CBOT: 2 (el duplicado del 03/01 se colapsa)
    assert q(db_path, "SELECT COUNT(*) FROM fact_precio_diario")[0][0] == 5
    assert q(db_path, "SELECT precio_usd_tn FROM v_precio_diario WHERE mercado='cbot' AND fecha='2024-01-03'") == [(411.0,)]


def test_calendar_is_continuous(db_path):
    assert q(db_path, "SELECT MIN(fecha), MAX(fecha), COUNT(*) FROM dim_fecha") == [("2024-01-02", "2024-01-03", 2)]


def test_fob_vs_cbot_view_joins(db_path):
    rows = q(db_path, "SELECT producto, fob_usd_tn, cbot_usd_tn, basis_usd_tn, a3500_ars_usd FROM v_fob_vs_cbot ORDER BY fecha, producto")
    assert ("soja", 450.0, 400.0, 50.0, 800.5) in rows
    # girasol no cotiza en Chicago: queda con NULL, no desaparece
    assert ("girasol", 580.0, None, None, 800.5) in rows


def test_provisional_campaigns_flagged(db_path):
    prov = q(db_path, "SELECT campania FROM v_produccion WHERE es_provisoria = 1 ORDER BY campania_inicio")
    assert prov == [("2023/24",), ("2024/25",)]


def test_reference_tables_loaded(db_path):
    assert q(db_path, "SELECT alicuota_actual_pct FROM v_retenciones WHERE producto='soja'") == [(24.0,)]
    assert q(db_path, "SELECT COUNT(*) FROM ref_gastos_embarque")[0][0] == 6


def test_retenciones_snapshot_month_is_not_called_vigencia(db_path):
    cols = {r[1] for r in q(db_path, "PRAGMA table_info(ref_retenciones)")}
    assert "alicuotas_al_mes" in cols and "vigente_desde_mes" not in cols
    assert q(db_path, "SELECT DISTINCT alicuotas_al_mes FROM v_retenciones") == [("2026-11",)]
    doc = q(db_path, "SELECT descripcion FROM meta_diccionario WHERE objeto='ref_retenciones' AND columna='alicuotas_al_mes'")
    assert doc and "NO es la fecha de entrada en vigencia" in doc[0][0]


def test_dictionary_covers_every_table_and_view(db_path):
    objetos = {r[0] for r in q(db_path, "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
    documentados = {r[0] for r in q(db_path, "SELECT objeto FROM meta_diccionario WHERE columna = ''")}
    assert objetos - documentados == set()


def test_failed_build_keeps_previous_db(fake_source, db_path):
    before = db_path.read_bytes()
    (fake_source / "data/cache/historico/fob.json").write_text("{ roto", encoding="utf-8")
    with pytest.raises(Exception):
        build_database(fake_source, db_path)
    assert db_path.read_bytes() == before
    assert not db_path.with_suffix(".db.tmp").exists()


def test_missing_source_file_is_clear(tmp_path):
    with pytest.raises(FileNotFoundError, match="fuente"):
        build_database(tmp_path, tmp_path / "x.db")
