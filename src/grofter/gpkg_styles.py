"""QGIS default styles stored in a GeoPackage (table layer_styles, as QGIS writes it), so a layer opens styled."""

import sqlite3
from datetime import UTC, datetime

DDL = """CREATE TABLE IF NOT EXISTS layer_styles (id INTEGER PRIMARY KEY AUTOINCREMENT, f_table_catalog TEXT(256),
    f_table_schema TEXT(256), f_table_name TEXT(256), f_geometry_column TEXT(256), styleName TEXT(30), styleQML TEXT,
    styleSLD TEXT, useAsDefault BOOLEAN, description TEXT, owner TEXT(30), ui TEXT(30), update_time DATETIME)"""
INSERT = (
    "INSERT INTO layer_styles (f_table_catalog, f_table_schema, f_table_name, f_geometry_column, styleName, styleQML, "
    "styleSLD, useAsDefault, description, owner, ui, update_time) VALUES ('', '', ?, 'geom', ?, ?, '', 1, ?, '', '', ?)"
)


def _now():
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _register(con, now):
    con.execute(
        "INSERT OR IGNORE INTO gpkg_contents (table_name, data_type, identifier, last_change) "
        "VALUES ('layer_styles', 'attributes', 'layer_styles', ?)",
        (now,),
    )


def replace_styles(path, styles):
    """styles: {layer: (qml, description)}. Each layer's styles are deleted and the default style inserted."""
    con = sqlite3.connect(str(path))
    con.execute(DDL)
    now = _now()
    for layer, (qml, desc) in styles.items():
        con.execute("DELETE FROM layer_styles WHERE f_table_name = ?", (layer,))
        con.execute(INSERT, (layer, layer, qml, desc, now))
    _register(con, now)
    con.commit()
    con.close()


def upsert_styles(path, styles):
    """styles: {layer: (qml, description)}. The layer's default style is replaced, or inserted if it has none."""
    con = sqlite3.connect(str(path))
    con.execute(DDL)
    now = _now()
    for layer, (qml, desc) in styles.items():
        n = con.execute(
            "UPDATE layer_styles SET styleQML = ?, description = ?, update_time = ? WHERE f_table_name = ? "
            "AND useAsDefault = 1",
            (qml, desc, now, layer),
        ).rowcount
        if not n:
            con.execute(INSERT, (layer, layer, qml, desc, now))
    _register(con, now)
    con.commit()
    con.close()


def read_default_style(path, layer):
    """The default QML of a layer, or None."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        r = con.execute(
            "SELECT styleQML FROM layer_styles WHERE f_table_name = ? AND useAsDefault = 1", (layer,)
        ).fetchone()
    finally:
        con.close()
    return r[0] if r else None
