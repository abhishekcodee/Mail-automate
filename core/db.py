"""Thin MySQL access layer on top of PyMySQL."""
import re
from contextlib import contextmanager
from pathlib import Path

import pymysql
from pymysql.cursors import DictCursor
from flask import g

from config import Config, BASE_DIR


class Result:
    __slots__ = ("rowcount", "lastrowid")

    def __init__(self, rowcount, lastrowid):
        self.rowcount = rowcount
        self.lastrowid = lastrowid


class Database:
    """Small helper around a PyMySQL connection (autocommit by default)."""

    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, args=None):
        with self.conn.cursor() as cur:
            cur.execute(sql, args)
            return list(cur.fetchall())

    def one(self, sql, args=None):
        with self.conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchone()

    def scalar(self, sql, args=None, default=None):
        row = self.one(sql, args)
        if not row:
            return default
        value = next(iter(row.values()))
        return default if value is None else value

    def execute(self, sql, args=None):
        with self.conn.cursor() as cur:
            cur.execute(sql, args)
            return Result(cur.rowcount, cur.lastrowid)

    def executemany(self, sql, seq):
        with self.conn.cursor() as cur:
            cur.executemany(sql, seq)
            return Result(cur.rowcount, cur.lastrowid)

    @contextmanager
    def transaction(self):
        self.conn.begin()
        try:
            yield self
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def ping(self):
        self.conn.ping(reconnect=True)

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass


def _ssl_options():
    if Config.DB_SSL_CA:
        return {"ca": Config.DB_SSL_CA}
    if Config.DB_SSL:
        import ssl
        return ssl.create_default_context()  # verifies the server certificate
    return None


def connect(use_database=True):
    conn = pymysql.connect(
        host=Config.DB_HOST,
        port=Config.DB_PORT,
        user=Config.DB_USER,
        password=Config.DB_PASSWORD,
        database=Config.DB_NAME if use_database else None,
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=True,
        connect_timeout=10,
        ssl=_ssl_options(),
    )
    return Database(conn)


def get_db():
    """Per-request connection, closed automatically at request teardown."""
    if "db" not in g:
        g.db = connect()
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _split_sql(text):
    # Remove comment lines, then split on ';' at line ends (schema has no procedures).
    lines = [ln for ln in text.splitlines() if not ln.strip().startswith("--")]
    statements = re.split(r";\s*(?:\n|$)", "\n".join(lines))
    return [s.strip() for s in statements if s.strip()]


def init_schema():
    """Create the database (if needed) and apply database/schema.sql."""
    if not re.fullmatch(r"[A-Za-z0-9_]+", Config.DB_NAME):
        raise ValueError("DB_NAME may only contain letters, digits and underscores")
    server = connect(use_database=False)
    try:
        server.execute(
            f"CREATE DATABASE IF NOT EXISTS `{Config.DB_NAME}` "
            "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )
    except pymysql.err.OperationalError as exc:
        # Managed/cloud databases often forbid CREATE DATABASE; the database
        # then has to exist already, which connect() below will verify.
        if not exc.args or exc.args[0] not in (1044, 1227):
            raise
    finally:
        server.close()

    db = connect()
    try:
        sql = Path(BASE_DIR, "database", "schema.sql").read_text(encoding="utf-8")
        for stmt in _split_sql(sql):
            head = stmt.lstrip().upper()
            if head.startswith("CREATE DATABASE") or head.startswith("USE "):
                continue  # database name comes from .env
            db.execute(stmt)
    finally:
        db.close()
