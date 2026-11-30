import os
import glob
import json
from typing import List, Dict, Optional, Any
from datetime import datetime
from collections import deque


def normalize_log(log: Dict[str, Any]) -> Dict[str, Any]:
    """Add the flat keys the dashboard reads to one filebeat document.

    filebeat/filebeat.yml sets `fields_under_root: false`, so log_type and
    source_host are nested under `fields`, the source file is at `log.file.path`
    and the collection time is `@timestamp`. The reader filtered on the nested
    paths but returned the document verbatim, while the dashboard read
    `log.source_host`, `log.log_type`, `log.file_path` and `log.timestamp` at the
    root - all undefined. That is why the Source Host dropdown only ever offered
    "All Hosts", expanded rows showed two blank badges and a blank timestamp, and
    Export JSON emitted nothing but the message, yet typing a host into the
    filter still worked: only the frontend was reading the wrong level.

    Normalising here rather than teaching the frontend the nested paths keeps one
    shape for every consumer of /raw-logs/recent. The keys are added, never
    replaced: a document that already carries them at the root (filebeat
    configured with fields_under_root, say) is left as it is.

    Verified against a real document from the redflags_aggregated_logs volume:
      @timestamp, fields.log_type, fields.source_host, log.file.path
    """
    if not isinstance(log, dict):
        return log

    fields = log.get("fields")
    if not isinstance(fields, dict):
        fields = {}

    log_file = log.get("log")
    if isinstance(log_file, dict):
        file_path = (log_file.get("file") or {}).get("path")
    else:
        file_path = None

    flat = {
        "log_type": fields.get("log_type"),
        "source_host": fields.get("source_host"),
        "file_path": file_path,
        "timestamp": log.get("@timestamp"),
    }

    normalized = dict(log)
    for key, value in flat.items():
        if normalized.get(key) is None and value is not None:
            normalized[key] = value

    return normalized

class RawLogReader:
    def __init__(self, log_dir):
        self.log_dir = log_dir

    def find_latest_log_file(self):
        files = self._log_files()

        if not files:
            return None

        # Last modified, not created: filebeat renames files as it rotates, and a
        # rename bumps ctime on the file it moved, which makes an already closed
        # file look like the newest one. The name breaks mtime ties.
        return max(files, key = lambda f: (os.path.getmtime(f), f))

    def _log_files(self):
        pattern = os.path.join(self.log_dir, "aggregated*.ndjson")
        return [f for f in glob.glob(pattern) if os.path.isfile(f)]
    
    def read_last_n_lines(
            self,
            filepath: str,
            n: int = 100,
            max_bytes: int = 10 * 1024 * 1024
    ):
        if not os.path.exists(filepath):
            return []
        
        file_size = os.path.getsize(filepath)

        if file_size == 0:
            return []
        
        lines = deque(maxlen = n)

        with open(filepath, "rb") as f:
            offset = min(file_size, max_bytes)
            f.seek(-offset, os.SEEK_END)

            chunk = f.read(offset)

            text = chunk.decode("utf-8", errors = "ignore")
            raw_lines = text.split("\n")

            if offset < file_size:
                raw_lines = raw_lines[1:]

            for line in raw_lines:
                line = line.strip()
                if not line:
                    continue

                try:
                    parsed = json.loads(line) 
                    lines.append(parsed)
                except json.JSONDecodeError:
                    continue
        
        return list(lines)
    
    def get_recent_logs(
            self,
            n: int = 100,
            log_type: Optional[str] = None,
            source_host: Optional[str] = None
    ):
        latest_file = self.find_latest_log_file()

        if not latest_file:
            return {
                "total_returned": 0,
                "source_file": None,
                "logs": [],
                "message": "No log files found"
            }
        
        all_logs = self.read_last_n_lines(latest_file, n = n*2)

        filtered_logs = []
        for log in all_logs:
            fields = log.get("fields", {})

            if log_type and fields.get("log_type") != log_type:
                continue

            if source_host and fields.get("source_host") != source_host:
                continue

            filtered_logs.append(normalize_log(log))

            if len(filtered_logs) >= n:
                break

        return {
            "total_returned": len(filtered_logs),
            "source_file": os.path.basename(latest_file),
            "logs": filtered_logs
        }
    
    def get_statistics(self):
        files = self._log_files()
        sizes = {}

        # A file can be rotated away between the glob and the stat, so skip the
        # ones that vanish instead of failing the whole request.
        for f in files:
            try:
                sizes[f] = os.path.getsize(f)
            except OSError:
                continue

        if not sizes:
            return {
                "total_files": 0,
                "total_size_bytes": 0,
                "latest_file": None
            }

        total_size = sum(sizes.values())
        latest = self.find_latest_log_file()

        if latest is None or latest not in sizes:
            latest = max(sizes)

        return {
            "total_files": len(sizes),
            "total_size_bytes": total_size,
            "total_size_mb": round(total_size / (1024 * 1024), 2),
            "latest_file": {
                "name": os.path.basename(latest),
                "size_bytes": sizes[latest],
                "created_at": datetime.fromtimestamp(os.path.getctime(latest)).isoformat()
            }
        }

LOG_DIR = os.getenv("LOG_INPUT_PATH", "/aggregated_logs")
raw_log_reader = RawLogReader(LOG_DIR)