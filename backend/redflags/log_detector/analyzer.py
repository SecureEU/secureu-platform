import json
import time
import requests
import glob
import os
from postgre_store import PostgresStorage
import config

# The only severities the API and the dashboard know about.
SEVERITY_LEVELS = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO")

# Fallback when the LLM gives nothing usable: Suricata's own priority, where 1 is
# the most severe.
SURICATA_SEVERITY_MAP = {1: "HIGH", 2: "MEDIUM", 3: "LOW"}

# A single record should never be larger than this; anything longer is a writer
# that lost its newline, not a log line.
MAX_LINE_BYTES = 10 * 1024 * 1024


def wait_for_ollama():
    print("Waiting for Ollama...")
    for attempt in range(60):
        try:
            HOST = os.getenv("OLLAMA_HOST", "redflags-ollama")
            PORT = os.getenv("OLLAMA_PORT", "11434")
            response = requests.get(f"http://{HOST}:{PORT}/api/tags", timeout=5)
            if response.status_code == 200:
                models = response.json().get('models', [])
                if any(config.OLLAMA_MODEL in m.get('name', '') for m in models):
                    print(f"Ollama ready with {config.OLLAMA_MODEL}")
                    return True
        except Exception:
            pass
        print(f"  Attempt {attempt + 1}/60...")
        time.sleep(2)
    print("Ollama timeout")
    return False


def analyze_alert_with_ollama(alert_data):
    """Send a Suricata alert to Ollama for detailed security analysis."""
    alert = alert_data.get("alert", {})
    src_ip = alert_data.get("src_ip", "unknown")
    dest_ip = alert_data.get("dest_ip", "unknown")
    src_port = alert_data.get("src_port", "")
    dest_port = alert_data.get("dest_port", "")
    proto = alert_data.get("proto", "unknown")
    timestamp = alert_data.get("timestamp", "")

    # Build a concise summary for the LLM
    alert_summary = (
        f"Suricata Alert:\n"
        f"  Timestamp: {timestamp}\n"
        f"  Signature: {alert.get('signature', 'N/A')}\n"
        f"  Category: {alert.get('category', 'N/A')}\n"
        f"  Severity: {alert.get('severity', 'N/A')}\n"
        f"  Action: {alert.get('action', 'N/A')}\n"
        f"  Source: {src_ip}:{src_port}\n"
        f"  Destination: {dest_ip}:{dest_port}\n"
        f"  Protocol: {proto}\n"
    )

    prompt = config.SURICATA_ALERT_PROMPT.format(alert_summary=alert_summary)

    try:
        HOST = os.getenv("OLLAMA_HOST", "redflags-ollama")
        PORT = os.getenv("OLLAMA_PORT", "11434")
        response = requests.post(
            f"http://{HOST}:{PORT}/api/generate",
            json={
                "model": config.OLLAMA_MODEL,
                "prompt": prompt,
                "stream": False,
                # Ollama reads sampling settings from "options"; passed at the top
                # level it is ignored and the model runs at its own default.
                "options": {"temperature": config.OLLAMA_TEMPERATURE},
            },
            timeout=config.OLLAMA_TIMEOUT,
        )

        if response.status_code != 200:
            print(f"  Ollama HTTP {response.status_code}")
            return None

        result = response.json()
        llm_output = result.get("response", "").strip()

        # Clean markdown code blocks if present
        if "```json" in llm_output:
            llm_output = llm_output.split("```json")[1].split("```")[0].strip()
        elif "```" in llm_output:
            llm_output = llm_output.split("```")[1].split("```")[0].strip()

        analysis = json.loads(llm_output)

        # The model is free to answer with a list or a bare string; only an
        # object has the fields everything downstream reads.
        if not isinstance(analysis, dict):
            print(f"  LLM returned {type(analysis).__name__}, not an object")
            return None

        return analysis
    except json.JSONDecodeError as e:
        print(f"  Invalid JSON from LLM: {e}")
        return None
    except Exception as e:
        print(f"  Ollama error: {e}")
        return None


def normalize_analysis(analysis, alert_data):
    """Correct the LLM's answer with the facts from the alert itself.

    The model is asked to echo the addresses back and reliably gets them wrong
    (it returns "ip:port" in the IP fields), which is why every incident used to
    be unattributable and /search/ip never matched anything. Severity is checked
    against the levels the API filters on, falling back to Suricata's priority.
    """
    alert = alert_data.get("alert", {})

    analysis["source_ip"] = alert_data.get("src_ip", "unknown")
    analysis["dest_ip"] = alert_data.get("dest_ip", "unknown")
    analysis["source_port"] = alert_data.get("src_port")
    analysis["dest_port"] = alert_data.get("dest_port")
    analysis["protocol"] = alert_data.get("proto", "unknown")
    analysis["signature"] = alert.get("signature", "")
    analysis["category"] = alert.get("category", "")
    analysis["suricata_severity"] = alert.get("severity")

    if alert_data.get("timestamp"):
        analysis["timestamp"] = alert_data["timestamp"]

    severity = str(analysis.get("severity", "")).strip().upper()
    if severity not in SEVERITY_LEVELS:
        severity = SURICATA_SEVERITY_MAP.get(alert.get("severity"), "INFO")
    analysis["severity"] = severity

    analysis["is_anomaly"] = bool(analysis.get("is_anomaly"))

    description = analysis.get("description")
    analysis["description"] = str(description) if description is not None else ""

    return analysis


def find_latest_log_file():
    pattern = os.path.join(config.LOG_DIR, "aggregated*.ndjson")
    files = [f for f in glob.glob(pattern) if os.path.isfile(f)]
    if not files:
        return None
    # Last modified, not created: filebeat renames files as it rotates, and the
    # rename bumps ctime on the file it moved away, which makes a closed file
    # look like the newest one. The name breaks mtime ties.
    return max(files, key=lambda f: (os.path.getmtime(f), f))


def tail_file(db, log_file, seek_end=True):
    if not os.path.exists(log_file):
        print(f"File not found: {log_file}")
        return

    print(f"Tailing: {os.path.basename(log_file)}")
    print("Filtering for Suricata alert events only, analyzing with Ollama...")
    processed = 0
    skipped = 0
    idle = 0
    pending = ""

    # errors="replace": readline() runs outside the per-record try below, so one
    # undecodable byte would otherwise take the whole detector down.
    with open(log_file, "r", errors="replace") as f:
        if seek_end:
            # Only for the file that was already there at start-up. A file we
            # rotated onto holds nothing but records nobody has analysed yet, so
            # it is read from the beginning instead of being skipped.
            f.seek(0, os.SEEK_END)

        while True:
            chunk = f.readline()

            if not chunk:
                # End of file. Anything buffered stays buffered: its newline has
                # not been written yet.
                #
                # filebeat rotates to a new aggregated-*.ndjson every hour. Without
                # this check the detector keeps tailing the file it opened at start-up
                # and stops producing incidents the moment the first rotation happens.
                idle += 1
                if idle % config.POLL_INTERVAL == 0:
                    latest = find_latest_log_file()
                    if latest and latest != log_file:
                        print(f"Rotated to: {os.path.basename(latest)} "
                              f"({processed} stored, {skipped} skipped)")
                        return
                time.sleep(1)
                continue

            # Tailing a file that is still being written hands back half a line.
            # Hold it until its newline arrives, otherwise both halves fail to
            # parse and the record is lost without a trace.
            if not chunk.endswith("\n"):
                pending += chunk
                if len(pending) > MAX_LINE_BYTES:
                    print("  Dropping oversized line")
                    pending = ""
                time.sleep(0.1)
                continue

            line = pending + chunk
            pending = ""

            if line.strip():
                try:
                    log_entry = json.loads(line)
                    if not isinstance(log_entry, dict):
                        skipped += 1
                        continue

                    message = log_entry.get("message", "")

                    if not message:
                        continue

                    # Parse the inner message (Suricata JSON embedded in filebeat)
                    try:
                        inner = json.loads(message)
                    except (json.JSONDecodeError, TypeError):
                        skipped += 1
                        continue

                    if not isinstance(inner, dict):
                        skipped += 1
                        continue

                    # Only process alert events
                    if inner.get("event_type") != "alert":
                        skipped += 1
                        continue

                    analysis = analyze_alert_with_ollama(inner)
                    if analysis:
                        analysis = normalize_analysis(analysis, inner)
                        log_entry["_parsed_alert"] = inner

                        incident_id = db.store_anomaly(log_entry, analysis)
                        if incident_id:
                            processed += 1
                            severity = analysis.get("severity", "UNKNOWN")
                            desc = analysis.get("description", "")[:80]
                            print(f"  [{severity}] #{incident_id}: {desc}")

                    time.sleep(config.RATE_LIMIT_DELAY)

                except json.JSONDecodeError:
                    skipped += 1
                except Exception as e:
                    print(f"Error processing log: {e}")


def main():
    print("Red Flags Detector (Ollama LLM, alerts only)")

    if not wait_for_ollama():
        return

    print("Waiting for PostgreSQL...")
    time.sleep(5)

    try:
        db = PostgresStorage()
    except Exception as e:
        print(f"Failed to initialize DB: {e}")
        return

    try:
        log_file = find_latest_log_file()

        if not log_file:
            print(f"No log files found in {config.LOG_DIR}")
            print("Waiting for logs...")
            while not log_file:
                time.sleep(config.POLL_INTERVAL)
                log_file = find_latest_log_file()

        # tail_file returns when the log rotates, so re-resolve and carry on.
        seek_end = True
        while True:
            print(f"Found log file: {os.path.basename(log_file)}")
            tail_file(db, log_file, seek_end=seek_end)
            seek_end = False

            log_file = find_latest_log_file()
            while not log_file:
                time.sleep(config.POLL_INTERVAL)
                log_file = find_latest_log_file()
    except KeyboardInterrupt:
        print("\nStopping analysis...")
    except Exception as e:
        print(f"Fatal error: {e}")
    finally:
        db.close()
        print("Shutdown complete")


if __name__ == "__main__":
    main()
