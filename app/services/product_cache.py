"""Persistent cache for normalized external registry records; never a source of invented facts."""
import json
from contextlib import contextmanager
import os
import sqlite3
import time
from pathlib import Path


class ProductCache:
    @staticmethod
    def path():
        return Path(os.getenv("ECOSCAN_CACHE_PATH", "cache/products.sqlite3"))

    @classmethod
    @contextmanager
    def connect(cls):
        path = cls.path()
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path, timeout=5)
        try:
            if str(path) != ":memory:":
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=NORMAL")
            with db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS products "
                    "(barcode TEXT PRIMARY KEY, payload TEXT NOT NULL, updated REAL NOT NULL)"
                )
                yield db
        finally:
            db.close()

    @classmethod
    def get(cls, barcode):
        with cls.connect() as db:
            row = db.execute(
                "SELECT payload, updated FROM products WHERE barcode = ?",
                (barcode,),
            ).fetchone()
        if row is None:
            return None, None
        try:
            payload = json.loads(row[0])
        except (ValueError, TypeError):
            return None, None
        if not isinstance(payload, dict):
            return None, None
        return payload, row[1]

    @classmethod
    def put(cls, barcode, product):
        with cls.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO products VALUES (?, ?, ?)",
                (barcode, json.dumps(product, allow_nan=False), time.time()),
            )

    @classmethod
    def count(cls) -> int:
        with cls.connect() as db:
            row = db.execute("SELECT COUNT(*) FROM products").fetchone()
        return int(row[0]) if row else 0
