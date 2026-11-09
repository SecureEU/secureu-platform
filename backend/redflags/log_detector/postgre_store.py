import psycopg2
from psycopg2.extras import Json
from datetime import datetime
from typing import Dict, Any, Optional
import config

# Mirrors the levels the API filters on; anything else is written as UNKNOWN
# rather than silently creating a severity nothing can query.
SEVERITY_LEVELS = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO")

# The table's CHECK constraint only accepts these.
LOG_TYPES = ("system", "web", "application")

class PostgresStorage:
    def __init__(self):
        self.conn = None
        self._connect()

    def _connect(self):
        try:
            self.conn = psycopg2.connect(
                host = config.POSTGRES_HOST,
                port = config.POSTGRES_PORT,
                database = config.POSTGRES_DB,
                user = config.POSTGRES_USER,
                password = config.POSTGRES_PASSWORD,
                connect_timeout = 5
            )
            self.conn.autocommit = True
            print(f"Connected to PostgreSQL: {config.POSTGRES_DB}")
        except Exception as e:
            print("Failed to connect...")
            raise

    def _reconnect(self):
        """Reopen a connection postgres closed under us.

        Without this the detector keeps the dead handle forever: every later
        alert is analysed, fails to store, and is dropped with nothing but a log
        line to show for it.
        """
        try:
            if self.conn is not None:
                self.conn.close()
        except Exception:
            pass

        try:
            self._connect()
            return True
        except Exception as e:
            print(f" Reconnect failed: {e}")
            return False

    def store_anomaly(self, log_data: Dict[str, Any], analysis_result: Dict[str, Any]):
        fields = log_data.get('fields') or {}

        # Extract fields from JSON imported log object
        log_type = fields.get('log_type', 'unknown')
        if log_type not in LOG_TYPES:
            # The CHECK constraint would reject the row and the alert would be
            # lost; 'application' is the catch-all bucket.
            log_type = 'application'

        # filebeat writes this as fields.source_host (see filebeat/filebeat.yml).
        # Reading fields.source is what made every incident ever stored come out
        # with source_host "unknown".
        source_host = fields.get('source_host') or 'unknown'
        raw_message = log_data.get('message', '')

        # Extract fields from LLM output
        severity = str(analysis_result.get('severity', '')).strip().upper()
        if severity not in SEVERITY_LEVELS:
            severity = 'UNKNOWN'

        # Parse event timestamp
        event_timestamp = analysis_result.get('timestamp')
        if event_timestamp:
            try:
                event_timestamp = datetime.fromisoformat(str(event_timestamp).replace('Z', '+00:00'))
            except Exception:
                event_timestamp = None
        else:
            event_timestamp = None

        query = """
            INSERT INTO security_incidents
            (log_type, source_host, raw_log_message, analysis_result, severity, event_timestamp)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id
        """
        params = (
            log_type,
            source_host,
            raw_message,
            Json(analysis_result),
            severity,
            event_timestamp
        )

        for attempt in (1, 2):
            try:
                with self.conn.cursor() as cursor:
                    cursor.execute(query, params)
                    incident_id = cursor.fetchone()[0]

                print(f"Stored incident #{incident_id}: [{log_type}] {severity} from {source_host}")
                return incident_id
            except (psycopg2.OperationalError, psycopg2.InterfaceError) as e:
                print(f" Database connection lost: {e}")
                if attempt == 2 or not self._reconnect():
                    return None
            except Exception as e:
                print(f" Database error: {e}")
                return None

    def get_incident_count(self):
        try:
            cursor = self.conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM security_incidents")
            count = cursor.fetchone()[0]
            cursor.close()
            return count
        except Exception as e:
            print(f"Error getting count: {e}")
            return 0
        
    def close(self):
        if self.conn:
            self.conn.close()
            print("PosrgreSQL connection closed")