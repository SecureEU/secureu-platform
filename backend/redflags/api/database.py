import os
import threading
import psycopg2
import psycopg2.pool
from psycopg2.extras import RealDictCursor
from typing import List, Dict, Optional, Any
from datetime import datetime, timedelta

# Every statement runs with a server-side timeout so a pathological query cannot
# pin a worker forever.
STATEMENT_TIMEOUT_MS = int(os.getenv("DB_STATEMENT_TIMEOUT_MS", "10000"))
POOL_MAX = int(os.getenv("DB_POOL_MAX", "8"))
WAIT_FOR_SLOT_SECONDS = 15

# Hard ceilings: no endpoint may pull the whole table into memory, whatever the
# caller asks for.
MAX_ROWS = 1000
MAX_TEMPLATE_ROWS = 20000


class Database:
    def __init__(self):
        # The pool is built on first use, not at import time: postgres being
        # down must not turn into a crash-looping API container.
        self._pool = None
        self._lock = threading.Lock()
        # Handlers run in the threadpool, which is wider than the pool, and
        # psycopg2's pool raises instead of waiting once it is full. Queue on a
        # semaphore so a burst of requests waits its turn rather than erroring.
        self._slots = threading.Semaphore(POOL_MAX)

    def _get_pool(self):
        with self._lock:
            if self._pool is None or self._pool.closed:
                self._pool = psycopg2.pool.ThreadedConnectionPool(
                    1,
                    POOL_MAX,
                    host = os.getenv("POSTGRES_HOST", "postgres"),
                    port = os.getenv("POSTGRES_PORT", "5432"),
                    database = os.getenv("POSTGRES_DB", "security_inc"),
                    user = os.getenv("POSTGRES_USER", "user123"),
                    password = os.getenv("POSTGRES_PASSWORD", "password123"),
                    cursor_factory = RealDictCursor,
                    connect_timeout = 5,
                    options = f"-c statement_timeout={STATEMENT_TIMEOUT_MS}"
                )
                print(f"API connected to PostgreSQL: {os.getenv('POSTGRES_DB')}")
            return self._pool

    def _query(self, query: str, params = None, one: bool = False):
        """Run one statement on a pooled connection and return its rows.

        Connections are kept in autocommit mode on purpose. With a single shared
        connection inside a transaction, one failed statement (an out-of-range
        integer is enough) leaves the transaction aborted and every later request
        on that connection fails with "current transaction is aborted" until the
        container is restarted.
        """
        if not self._slots.acquire(timeout = WAIT_FOR_SLOT_SECONDS):
            raise psycopg2.pool.PoolError("timed out waiting for a database connection")

        try:
            last_error = None

            for attempt in (1, 2):
                pool = self._get_pool()
                conn = pool.getconn()
                try:
                    if conn.closed:
                        raise psycopg2.InterfaceError("connection already closed")

                    conn.autocommit = True
                    with conn.cursor() as cursor:
                        cursor.execute(query, params)
                        rows = cursor.fetchone() if one else cursor.fetchall()

                    pool.putconn(conn)
                    return rows

                except (psycopg2.OperationalError, psycopg2.InterfaceError) as e:
                    # The connection died under us (postgres restarted, idle
                    # timeout). Drop it and retry once on a fresh one instead of
                    # failing until somebody restarts the API.
                    pool.putconn(conn, close = True)
                    last_error = e
                except Exception:
                    pool.putconn(conn)
                    raise

            raise last_error
        finally:
            self._slots.release()

    def get_incidents(
            self,
            limit: int = 10,
            offset: int = 0,
            severity: Optional[str] = None,
            log_type: Optional[str] = None,
            source_host: Optional[str] = None,
            date_from: Optional[datetime] = None,
            date_to: Optional[datetime] = None
    ):

        # Query builder
        query = "SELECT * FROM security_incidents WHERE 1=1"
        params = []

        if severity:
            query += " AND severity = %s"
            params.append(severity)

        if log_type:
            query += " AND log_type = %s"
            params.append(log_type)

        if source_host:
            query += " AND source_host = %s"
            params.append(source_host)

        if date_from:
            query += " AND created_at >= %s"
            params.append(date_from)

        if date_to:
            query += " AND created_at <= %s"
            params.append(date_to)

        # Order by newest entries
        query += " ORDER BY created_at DESC"

        query += " LIMIT %s OFFSET %s"
        params.extend([min(limit, MAX_ROWS), offset])

        return self._query(query, params)

    def get_incidents_by_timerange(
            self,
            hours: int = 2,
            log_type: Optional[str] = None,
            severity: Optional[str] = None,
            anomaly_only: bool = False,
            max_rows: int = MAX_TEMPLATE_ROWS
    ):
        query = """
            SELECT id, raw_log_message, severity, log_type, created_at
            FROM security_incidents
            WHERE created_at >= NOW() - make_interval(hours => %s)
            """
        params = [hours]

        if log_type:
            query += " AND log_type = %s"
            params.append(log_type)

        if severity:
            query += " AND severity = %s"
            params.append(severity)

        if anomaly_only:
            # Compared as jsonb rather than cast to boolean: anything the LLM
            # wrote that is not a JSON boolean would make ::boolean raise.
            query += " AND analysis_result->'is_anomaly' = 'true'::jsonb"

        query += " ORDER BY created_at ASC LIMIT %s"
        params.append(min(max_rows, MAX_TEMPLATE_ROWS))

        return self._query(query, params)

    def get_single_incident(self, incident_id: int):
        return self._query(
            "SELECT * FROM security_incidents WHERE id = %s",
            (incident_id, )
        )

    def get_stats(self,
                  hours: int = 24
    ):
        if hours and hours > 0:
            time_filter = "WHERE created_at >= NOW() - make_interval(hours => %s)"
            time_params = (hours, )
        else:
            time_filter = ""
            time_params = None

        # Total incidents within time range
        total = self._query(
            f"SELECT COUNT(*) as total FROM security_incidents {time_filter}",
            time_params,
            one = True
        )["total"]

        # Filter by assigned severity (within time range)
        by_severity = {
            row["severity"]: row["count"]
            for row in self._query(f"""
                SELECT severity, COUNT(*) as count
                FROM security_incidents
                {time_filter}
                GROUP BY severity
                ORDER BY
                    CASE severity
                        WHEN 'CRITICAL' THEN 1
                        WHEN 'HIGH' THEN 2
                        WHEN 'MEDIUM' THEN 3
                        WHEN 'LOW' THEN 4
                        WHEN 'INFO' THEN 5
                        ELSE 6
                    END
                """, time_params)
        }

        # Filter by log type (within time range)
        by_log_type = {
            row["log_type"]: row["count"]
            for row in self._query(f"""
                SELECT log_type, COUNT(*) as count
                FROM security_incidents
                {time_filter}
                GROUP BY log_type
            """, time_params)
        }

        # Top source hosts (within time range)
        top_hosts = [
            {"host": row["source_host"], "count": row["count"]}
            for row in self._query(f"""
                SELECT source_host, COUNT(*) as count
                FROM security_incidents
                {time_filter}
                GROUP BY source_host
                ORDER BY count DESC
                LIMIT 5
            """, time_params)
        ]

        return {
            "total_incidents": total,
            "by_severity": by_severity,
            "by_log_type": by_log_type,
            "time_range_hours": hours if hours else None,
            "top_source_hosts": top_hosts
        }

    def search_by_ip(self, ip_address, limit: int = MAX_ROWS):
        return self._query("""
                SELECT * FROM security_incidents
                WHERE analysis_result->>'source_ip' = %s
                ORDER BY created_at DESC
                LIMIT %s
        """, (ip_address, min(limit, MAX_ROWS)))

    def get_recent(self, hours: int = 24, limit: int = MAX_ROWS):
        return self._query("""
                SELECT * FROM security_incidents
                WHERE created_at >= NOW() - make_interval(hours => %s)
                ORDER BY created_at DESC
                LIMIT %s
        """, (hours, min(limit, MAX_ROWS)))

    def close(self):
        with self._lock:
            if self._pool and not self._pool.closed:
                self._pool.closeall()
                print("API database connection closed")

db = Database()
