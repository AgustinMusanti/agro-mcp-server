import pytest

from agro_mcp import db


def test_select_works(db_path):
    res = db.run_query("SELECT COUNT(*) AS n FROM fact_precio_diario;", db_path=db_path)
    assert res["columns"] == ["n"] and res["rows"] == [[5]] and not res["truncated"]


@pytest.mark.parametrize(
    "sql",
    ["-- promedio\nSELECT 1", "/* nota */ SELECT 1", "  -- a\n  -- b\n/* c */\nWITH x AS (SELECT 1) SELECT * FROM x", "SELECT 1 -- final"],
)
def test_leading_and_trailing_comments_allowed(db_path, sql):
    assert db.run_query(sql, db_path=db_path)["row_count"] == 1


@pytest.mark.parametrize("sql", ["-- solo comentario", "/* solo */", "-- c\nDELETE FROM dim_producto", "/* c */ DROP TABLE dim_producto"])
def test_comments_do_not_bypass_validation(db_path, sql):
    with pytest.raises(db.QueryError):
        db.run_query(sql, db_path=db_path)
    assert db.run_query("SELECT COUNT(*) FROM dim_producto", db_path=db_path)["rows"] == [[7]]


def test_cte_allowed(db_path):
    res = db.run_query("WITH x AS (SELECT 1 AS a) SELECT a FROM x", db_path=db_path)
    assert res["rows"] == [[1]]


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM dim_producto",
        "DROP TABLE dim_producto",
        "INSERT INTO dim_fuente (codigo) VALUES ('x')",
        "UPDATE dim_producto SET nombre='x'",
        "PRAGMA writable_schema = ON",
        "ATTACH DATABASE 'otra.db' AS o",
        "   ",
    ],
)
def test_writes_and_non_select_rejected(db_path, sql):
    with pytest.raises(db.QueryError):
        db.run_query(sql, db_path=db_path)


def test_stacked_statements_rejected(db_path):
    with pytest.raises(db.QueryError):
        db.run_query("SELECT 1; DROP TABLE dim_producto", db_path=db_path)
    assert db.run_query("SELECT COUNT(*) FROM dim_producto", db_path=db_path)["rows"] == [[7]]


def test_write_inside_cte_denied(db_path):
    # Aunque empiece con WITH, el authorizer bloquea la escritura.
    with pytest.raises(db.QueryError):
        db.run_query("WITH x AS (SELECT 1) DELETE FROM dim_producto", db_path=db_path)


def test_row_limit_truncates(db_path):
    res = db.run_query("SELECT * FROM dim_producto", max_rows=3, db_path=db_path)
    assert res["row_count"] == 3 and res["truncated"] is True


def test_timeout_aborts_runaway_query(db_path):
    sql = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT COUNT(*) FROM c"
    with pytest.raises(db.QueryError, match="tiempo máximo"):
        db.run_query(sql, timeout_s=0.3, db_path=db_path)


def test_sql_error_is_readable(db_path):
    with pytest.raises(db.QueryError, match="Error de SQL"):
        db.run_query("SELECT * FROM no_existe", db_path=db_path)


def test_missing_db_message(tmp_path):
    with pytest.raises(db.QueryError, match="ingesta"):
        db.run_query("SELECT 1", db_path=tmp_path / "nada.db")


def test_list_and_describe(db_path):
    names = {o["name"] for o in db.list_objects(db_path)}
    assert {"fact_precio_diario", "v_fob_vs_cbot", "dim_fecha"} <= names
    d = db.describe("fact_precio_diario", db_path)
    assert {c["name"] for c in d["columns"]} >= {"fecha_id", "precio_usd_tn"}
    assert any(c["description"] for c in d["columns"])
    assert {"column": "producto_id", "references": "dim_producto.producto_id"} in d["foreign_keys"]


@pytest.mark.parametrize("name", ["x; DROP TABLE dim_producto", "no_existe", '"dim_producto"', ""])
def test_table_name_is_validated(db_path, name):
    with pytest.raises(db.QueryError):
        db.describe(name, db_path)
    with pytest.raises(db.QueryError):
        db.sample_rows(name, 5, db_path)


def test_sample_limit_clamped(db_path):
    assert db.sample_rows("dim_fecha", 999, db_path)["row_count"] == 2
    assert db.sample_rows("dim_fecha", 0, db_path)["row_count"] == 1
