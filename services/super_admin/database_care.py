"""Looking after the database from System Health: its size, a check of its structure, and optimizing it."""
from sqlalchemy import func, inspect, select, text

from database.connection import db

from services.super_admin import backup_service


def _postgres():
    return db.engine.dialect.name == "postgresql"


def check():
    """The problems found, as sentences; an empty list means the structure matches this version of the system."""
    found, inspector = [], inspect(db.engine)
    existing = set(inspector.get_table_names())
    for table in db.metadata.sorted_tables:
        if table.name not in existing:
            found.append(f"The table {table.name} is missing.")
            continue
        columns = {column["name"] for column in inspector.get_columns(table.name)}
        missing = [column.name for column in table.columns if column.name not in columns]
        if missing:
            found.append(f"{table.name} has no column {', '.join(missing)}.")
        else:
            with db.engine.connect() as conn:  # the table can really be read
                conn.execute(select(func.count()).select_from(table)).scalar()
    return found


def tables():
    """[{"name", "rows", "size", "dead", "optimized"}], the largest first. PostgreSQL keeps these figures itself."""
    names = {table.name for table in db.metadata.sorted_tables}
    if not _postgres():
        return sorted(({"name": n, "rows": db.session.execute(text(f'SELECT COUNT(*) FROM "{n}"')).scalar(), "size": None,
                        "dead": None, "optimized": None} for n in names), key=lambda t: -t["rows"])
    rows = db.session.execute(text(
        "SELECT relname, n_live_tup, n_dead_tup, pg_total_relation_size(relid) AS size, "
        "GREATEST(last_vacuum, last_autovacuum) AS optimized FROM pg_stat_user_tables WHERE schemaname = current_schema() "
        "ORDER BY size DESC")).mappings()
    return [{"name": r["relname"], "rows": r["n_live_tup"], "size": r["size"], "dead": r["n_dead_tup"],
             "optimized": r["optimized"]} for r in rows if r["relname"] in names]


def connections():
    """The other connections of this account to this database, the longest in their state first. Not the text of what
    they run, which can hold personal data. None: this database does not tell."""
    if not _postgres():
        return None
    return [dict(r) for r in db.session.execute(text(
        "SELECT pid, COALESCE(NULLIF(application_name, ''), 'Unnamed') AS application, COALESCE(state, 'unknown') AS state, "
        "EXTRACT(EPOCH FROM now() - COALESCE(state_change, backend_start))::bigint AS seconds, backend_start "
        "FROM pg_stat_activity WHERE datname = current_database() AND usename = current_user AND pid <> pg_backend_pid() "
        "ORDER BY seconds DESC NULLS LAST")).mappings()]


def end_connection(pid):
    """Whether the connection was ended. Only one that connections() lists."""
    return bool(_postgres() and db.session.execute(text(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE pid = :pid AND datname = current_database() "
        "AND usename = current_user AND pid <> pg_backend_pid()"), {"pid": pid}).scalar())


def optimize(only=None):
    """Reclaim the space of deleted rows and refresh the statistics searches rely on. No record is changed."""
    names = [table.name for table in backup_service.database_tables() if only in (None, table.name)]
    with db.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        for name in names:
            conn.execute(text(f'VACUUM (ANALYZE) "{name}"' if _postgres() else f'ANALYZE "{name}"'))
    return len(names)
