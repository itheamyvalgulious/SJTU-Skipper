from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from sqlite3 import Connection as SQLiteConnection

from sqlalchemy import URL, Connection, Engine, create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import ConnectionPoolEntry, NullPool


def create_sqlite_engine(path: Path, *, wal: bool = False) -> Engine:
    path.parent.mkdir(parents=True, exist_ok=True)
    if wal:
        path.touch(mode=0o600, exist_ok=True)
        path.chmod(0o600)
    engine = create_engine(
        URL.create("sqlite+pysqlite", database=str(path)),
        hide_parameters=True,
        poolclass=None if wal else NullPool,
    )

    @event.listens_for(engine, "connect")
    def configure(db: SQLiteConnection, _: ConnectionPoolEntry) -> None:
        db.isolation_level = None
        db.execute("PRAGMA foreign_keys=ON")
        if wal:
            db.execute("PRAGMA busy_timeout=5000")
            db.execute("PRAGMA journal_mode=WAL").fetchone()
            db.execute("PRAGMA synchronous=NORMAL")

    @event.listens_for(engine, "begin")
    def begin(connection: Connection) -> None:
        write = connection.get_execution_options().get("write")
        connection.exec_driver_sql("BEGIN IMMEDIATE" if write else "BEGIN")

    return engine


@contextmanager
def transaction(engine: Engine, *, write: bool = False) -> Generator[Session]:
    with Session(engine) as session, session.begin():
        session.connection(execution_options={"write": write})
        yield session
