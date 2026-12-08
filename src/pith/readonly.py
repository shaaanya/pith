"""A read-only view of a Pith home for tools that must never change it (the MCP server).

The database opens with SQLite `mode=ro` and `query_only`, nothing is migrated or backfilled, and
the services a write or a model call would need are replaced by objects that refuse."""
import sqlite3

from pith.config import Config
from pith.services import Services
from pith.store.blobs import BlobStore
from pith.store.db import latest_version


class ReadOnlyError(Exception):
    """The home cannot be opened for reading (missing, or its schema is not current)."""


class _Refused:  # pylint: disable=too-few-public-methods  # a guard, not an API
    """Stands in for a service that read-only access must not use."""

    def __init__(self, name: str):
        self._name = name

    def __getattr__(self, attr):
        raise PermissionError(f"{self._name}.{attr} is not available: this view is read-only")


class _NoModels(_Refused):  # pylint: disable=too-few-public-methods
    """Registry stand-in: no embedder or reranker is configured, any other use is refused."""

    def __init__(self):
        super().__init__("registry")

    def first(self, task: str):  # pylint: disable=unused-argument
        """No backend for any task."""


def open_readonly(cfg: Config) -> Services:
    """Services over `cfg.home` that can read the database and nothing else.
    ReadOnlyError if the database is absent or older than this version of Pith."""
    if not cfg.db_path.is_file():
        raise ReadOnlyError(f"no Pith database at {cfg.db_path}")
    conn = sqlite3.connect(f"{cfg.db_path.resolve().as_uri()}?mode=ro", uri=True,
                           isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    if conn.execute("PRAGMA user_version").fetchone()[0] < latest_version():
        conn.close()
        raise ReadOnlyError("the database needs an update: run any other pith command once")
    return Services(cfg, conn, BlobStore(cfg.blobs_dir), _Refused("inbox"), _Refused("queue"),
                    _NoModels())
