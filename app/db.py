"""Database connection pool.

Design notes (relevant for Neon's pooled endpoint, which runs PgBouncer in
transaction mode):
  * Every request does all of its work inside ONE explicit transaction.
    Correctness relies only on transaction-scoped state (row locks taken with
    SELECT ... FOR UPDATE are released at COMMIT/ROLLBACK). Nothing depends on
    session state that would leak between pooled clients.
  * prepare_threshold=None disables server-side prepared statements, which
    are session state and are not safe behind every transaction pooler.
  * Isolation level is READ COMMITTED (PostgreSQL's default), set explicitly.
"""

from psycopg import IsolationLevel
from psycopg_pool import ConnectionPool


def _configure(conn) -> None:
    conn.isolation_level = IsolationLevel.READ_COMMITTED


def create_pool(database_url: str, max_size: int) -> ConnectionPool:
    pool = ConnectionPool(
        conninfo=database_url,
        min_size=1,
        max_size=max_size,
        kwargs={"prepare_threshold": None, "autocommit": False},
        configure=_configure,
        check=ConnectionPool.check_connection,  # drop dead connections (e.g. Neon idle suspend)
        open=False,
    )
    pool.open(wait=False)
    return pool
