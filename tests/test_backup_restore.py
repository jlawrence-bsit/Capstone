"""Restoring the rows of a backup. Uses a temporary table in a transaction that is rolled back: no real table is touched."""
import json

import pytest
from sqlalchemy import ARRAY, Column, Integer, LargeBinary, MetaData, String, Table, select, text
from sqlalchemy.dialects.postgresql import JSONB

from clients import app  # noqa: F401
from database.connection import db
from services.super_admin import backup_service


@pytest.fixture
def connection(app):  # noqa: F811
    with app.app_context():
        if db.engine.dialect.name != "postgresql":
            pytest.skip("PostgreSQL only")
        with db.engine.connect() as conn:
            yield conn
            conn.rollback()


def test_every_kind_of_value_comes_back_as_it_was(connection):
    table = Table("backup_restore_check", MetaData(), Column("id", Integer, primary_key=True), Column("name", String(50)),
                  Column("details", JSONB, nullable=False), Column("cells", JSONB), Column("days", ARRAY(Integer)),
                  Column("body", LargeBinary), prefixes=["TEMPORARY"])
    table.create(connection)
    rows = [
        {"id": 1, "name": "a", "details": {"Serial No.": "X:1", "n": [1, 2]}, "cells": [["Año", 'say "hi"']], "days": [7, 3], "body": b"\x00\xff"},
        {"id": 2, "name": None, "details": [], "cells": None, "days": [], "body": b""},
        {"id": 3, "name": "c", "details": None, "cells": "text", "days": None, "body": None},
    ]
    stored = [json.loads(json.dumps({k: backup_service._encode(v) for k, v in row.items()})) for row in rows]

    backup_service._insert_rows(connection, table, [{k: backup_service._decode(v) for k, v in row.items()} for row in stored])

    assert [dict(r) for r in connection.execute(select(table).order_by(table.c.id)).mappings()] == rows
    # An empty value stays empty, and a JSON null stays a JSON null where the column cannot be empty.
    assert connection.execute(text("SELECT cells IS NULL FROM backup_restore_check WHERE id = 2")).scalar()
    assert connection.execute(text("SELECT details = 'null'::jsonb FROM backup_restore_check WHERE id = 3")).scalar()
