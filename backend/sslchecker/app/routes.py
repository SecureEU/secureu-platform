import ipaddress
import json
import re
import socket
from flask import Blueprint
from flask import Response, current_app, jsonify, request
from . import derive
from .db import insert_scan_result, get_scans, get_scan, get_latest_scans
from app.services.certificate import get_certificate
from app.services.headers import get_header
from app.services.protocols import get_protocols_nmap
from app.services.ai_overview import get_ai_overview, analyze_with_ai, stream_ai_overview
from app.services.heartbleed import check_heartbleed

main_blueprint = Blueprint('main', __name__)

# Every field below used to go straight to a socket, to sqlite or to nmap, so a
# string where a number belonged came back as a 500 with the exception text in
# it. Validation lives here, at the boundary, and the scanners keep taking the
# arguments they always took.
MAX_HOSTNAME_LENGTH = 253       # the longest legal DNS name
MAX_QUESTION_LENGTH = 4000      # a question, not a document: this is the prompt
MAX_SCAN_ID = 2 ** 63 - 1       # beyond this sqlite raises OverflowError

# A hostname or an IP literal. The leading character must be alphanumeric, which
# is what keeps a value like "-oN/tmp/x" out of nmap's option parser - the
# hostname is passed to nmap as an argument, and nmap would read a leading dash
# as a flag (-oN writes a file, --script runs arbitrary NSE).
HOSTNAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9._:-]*[A-Za-z0-9])?$")


def _json_object():
    """(body, error_response) - exactly one is set.

    request.get_json() raises for a missing or non-JSON body, and returns None,
    a list or a number for a body that is valid JSON but not an object; every
    one of those reached .get() and produced a 500.
    """
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None, (jsonify({"error": "A JSON object body is required"}), 400)
    return data, None


def _clean_hostname(value):
    """(hostname, error_message) - exactly one is set."""
    if not isinstance(value, str):
        return None, "hostname must be a string"

    host = value.strip()
    if not host:
        return None, "hostname is required"
    if len(host) > MAX_HOSTNAME_LENGTH:
        return None, f"hostname must be at most {MAX_HOSTNAME_LENGTH} characters"
    if not HOSTNAME_RE.match(host):
        return None, "hostname must be a domain name or an IP address"

    # Private ranges stay scannable on purpose: this is an on-premise scanner and
    # internal assets are most of what it is pointed at. Loopback, link-local
    # (which covers the 169.254.169.254 cloud metadata address) and 0.0.0.0 are
    # not assets, they are the scanner reading itself and its own host.
    if host.lower() == "localhost":
        return None, "that address is not a scannable host"

    # Checked on the resolved addresses rather than on the literal, because the
    # resolver reads "127.1", "2130706433" and "0x7f000001" as 127.0.0.1 while
    # ipaddress.ip_address rejects all three as malformed - a literal-only check
    # let every one of them through to a scan of this container. The scanners
    # resolve again when they connect, so a name whose answer changes in between
    # is not covered.
    try:
        resolved = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror:
        # Clearer than letting the scanners report that nothing answered.
        return None, f"{host} does not resolve"
    for info in resolved:
        try:
            address = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if address.is_loopback or address.is_link_local or address.is_unspecified:
            return None, "that address is not a scannable host"

    return host, None


def _clean_port(value):
    """(port, error_message). A missing port, or the null the frontend sends
    when parseInt() returns NaN, means the HTTPS default."""
    if value is None:
        return 443, None
    # bool is an int subclass, so True would otherwise pass as port 1.
    if isinstance(value, bool):
        return None, "port must be a number between 1 and 65535"
    if isinstance(value, str):
        value = value.strip()
        if not value.isdigit():
            return None, "port must be a number between 1 and 65535"
        value = int(value)
    if not isinstance(value, int) or not 1 <= value <= 65535:
        return None, "port must be a number between 1 and 65535"
    return value, None


def _clean_scan_id(value, field="id"):
    """(scan_id, error_message). The frontend sends String(host.id)."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None, f"{field} must be a number"
    if isinstance(value, str):
        value = value.strip()
    try:
        scan_id = int(value)
    except (TypeError, ValueError):
        return None, f"{field} must be a number"
    if not 0 < scan_id <= MAX_SCAN_ID:
        return None, f"{field} must be a positive number"
    return scan_id, None


def _stored(value):
    """A scan result on its way into a TEXT column, without turning a missing
    value into the string "None".

    Every field below used to be wrapped in str(), so a certificate field the
    scan never read stored the literal four-character string "None" - which is
    truthy in JavaScript, and is what rendered "None (None days remaining)" in
    the certificate panel. The two large integers (the serial number and the RSA
    modulus) do have to be stored as text: they do not fit a sqlite INTEGER.
    """
    return None if value is None else str(value)


def _clean_question(value):
    """(question, error_message). The question becomes the model prompt, so an
    unbounded one is an unbounded generation."""
    if not isinstance(value, str):
        return None, "question must be a string"
    question = value.strip()
    if not question:
        return None, "question is required"
    if len(question) > MAX_QUESTION_LENGTH:
        return None, f"question must be at most {MAX_QUESTION_LENGTH} characters"
    return question, None

@main_blueprint.route('/api/scan', methods=['POST'])
@main_blueprint.route('/api/check', methods=['POST'])
def check_ssl():
    data, error = _json_object()
    if error:
        return error

    hostname, problem = _clean_hostname(data.get('hostname'))
    if problem:
        return jsonify({"error": problem}), 400

    port, problem = _clean_port(data.get('port'))
    if problem:
        return jsonify({"error": problem}), 400

    generate_ai = bool(data.get("generateAI"))

    try:
        headers = get_header(hostname, port)
        cert_details = get_certificate(hostname, port)
        cipher_details = get_protocols_nmap(hostname, port)
        heartbleed = check_heartbleed(hostname, port)

        headers_ok = headers.get("success") is not False
        cert_ok = cert_details.get("success") is not False
        ciphers_ok = cipher_details.get("success") is not False

        if not (headers_ok or cert_ok or ciphers_ok):
            # Nothing reached the host, or nothing on that port speaks TLS.
            # Either way there is no scan to record. That is the target the
            # caller asked for, not a fault in this service, so it is a 4xx - it
            # used to be a 500 with the raw socket errors as the body.
            return jsonify({
                "error": f"Could not scan {hostname}:{port}. No SSL/TLS service "
                         "answered on that port.",
            }), 400

        # What the branch here used to do: when the header fetch and the
        # certificate read had both failed, it searched their error text for
        # "SSL" and recorded the host as supporting SSLv3 if it found it. Every
        # ssl.SSLError message contains "SSL", so a plain-HTTP port, or any
        # handshake the scanner could not complete, was stored as
        # sslv3_supported and reported to the user as "POODLE: Affected".
        # nmap's SSLv3 table is the only source for that now - which is also
        # the table extract_tls_info used to discard.
        #
        # "status" records whether every check ran, which is what /api/host
        # reports as has_issues and the UI as a partial scan. It is not a
        # verdict on the host: that is "vulnerable", derived from the findings.
        status = headers_ok and cert_ok and ciphers_ok

        ai_analysis_text = "No AI analysis was generated. Tick the AI checkbox in the scanner tab to request one."
        if generate_ai:
            # The local model needs no API key; a failure comes back as text.
            ai_analysis_response = analyze_with_ai(headers, cert_details, cipher_details, heartbleed)
            ai_analysis_text = ai_analysis_response.get("response")

        subject = cert_details.get("subject")

        insert_scan_result(
            hostname,
            port,
            _stored((headers.get("header_values") or {}).get("server")),
            _stored(headers.get("ssl_version")),
            _stored(headers.get("cipher_suite")),
            json.dumps(headers.get("header_values")),
            _stored(cert_details.get("key_type")),
            _stored(cert_details.get("key_size")),
            _stored(cert_details.get("serial_number")),
            # JSON rather than the Python repr this used to store, so the
            # subject can be read back as a list of components.
            None if subject is None else json.dumps(subject),
            _stored(cert_details.get("issuer")),
            _stored(cert_details.get("valid_until")),
            _stored(cert_details.get("expires_in")),
            cert_details.get("has_expired"),
            status,
            _stored(cert_details.get("rsa_modulus_n")),
            _stored(cert_details.get("rsa_modulus_e")),
            json.dumps(cipher_details.get("protocols")),
            _stored(ai_analysis_text),
            # None where a check could not run, stored as NULL and read back as
            # "not tested". These used to be coerced to False.
            cipher_details.get("weak_ciphers"),
            cipher_details.get("sslv3"),
            cipher_details.get("tls1"),
            cipher_details.get("tls1_1"),
            heartbleed.get("heartbleed")
        )

        return "", 204

    except Exception:
        # str(e) used to be the response body, which handed the caller exception
        # text from the scanners. The detail belongs in the container log.
        current_app.logger.exception("Scan of %s:%s failed", hostname, port)
        return jsonify({
            "error": "The scan failed unexpectedly. See the service log for details."
        }), 500


@main_blueprint.route('/api/scans', methods=['GET'])
def get_all_scans():
    results = get_scans()
    return results


@main_blueprint.route("/api/host", methods=["POST"])
def get_host_details():
    data, error = _json_object()
    if error:
        return error

    scan_id, problem = _clean_scan_id(data.get("id"))
    if problem:
        return jsonify({"error": problem}), 400

    row = get_scan(scan_id)
    if row is None:
        return jsonify({"error": "Scan not found"}), 404

    # Parse header_values JSON
    header_values = {}
    if row.get("header_values"):
        try:
            header_values = json.loads(row["header_values"]) if isinstance(row["header_values"], str) else row["header_values"]
        except (json.JSONDecodeError, TypeError):
            header_values = {}
        if not isinstance(header_values, dict):
            # A scan whose header fetch failed stored the JSON text "null", which
            # is truthy as a string and parses to None - and None.get() below was
            # a 500 for every such host.
            header_values = {}

    # Parse protocols JSON
    protocols_json = None
    if row.get("protocols"):
        try:
            protocols_json = json.loads(row["protocols"]) if isinstance(row["protocols"], str) else row["protocols"]
        except (json.JSONDecodeError, TypeError):
            protocols_json = None

    # The same derivation /api/scans runs, so the host list and this page cannot
    # report different verdicts for one scan.
    checks = derive.findings(row)

    # Only report on headers when the fetch actually returned some. The ten keys
    # used to be emitted as null for a scan whose header fetch had failed, and
    # the UI - which only skips a key that is `undefined` - drew all ten as
    # missing, reporting "10 security headers missing" for a host it had never
    # managed to ask.
    headers_block = {"success": bool(header_values)}
    if header_values:
        headers_block.update({
            "strict_transport_security": header_values.get("strict-transport-security"),
            "content_security_policy": header_values.get("content-security-policy"),
            "x_frame_options": header_values.get("x-frame-options"),
            "x_content_type_options": header_values.get("x-content-type-options"),
            "x_xss_protection": header_values.get("x-xss-protection"),
            "referrer_policy": header_values.get("referrer-policy"),
            "permissions_policy": header_values.get("permissions-policy"),
            "cross_origin_opener_policy": header_values.get("cross-origin-opener-policy"),
            "cross_origin_embedder_policy": header_values.get("cross-origin-embedder-policy"),
            "cross_origin_resource_policy": header_values.get("cross-origin-resource-policy"),
        })

    analysis = derive.text(row.get("ai_analysis"))

    return jsonify({
        "scan": derive.scan(row),
        "certificate": derive.certificate(row),
        # null means "not tested" for every check here. rc4, crime, freak,
        # logjam and sweet32 used to be hardcoded False next to an unconditional
        # success: True, so the UI drew five green "Safe" tiles for five checks
        # that had never been made.
        "protocols": {
            "success": checks["ciphers_tested"],
            "rc4": checks["rc4"],
            "heartbleed": checks["heartbleed"],
            "poodle": checks["poodle"],
            "beast": checks["beast"],
            "crime": checks["crime"],
            "freak": checks["freak"],
            "logjam": checks["logjam"],
            "sweet32": checks["sweet32"],
            "insecure_ciphers": checks["insecure_ciphers"],
            "weak_ciphers": checks["weak_ciphers"],
            "protocols_json": protocols_json,
        },
        "headers": headers_block,
        "ai": {
            # A scan that asked for no analysis stores a sentence saying so;
            # that is not an analysis, and the frontend should not have to
            # recognise it by substring.
            "success": bool(analysis) and not analysis.startswith("No AI analysis"),
            "analysis": analysis,
        },
        "subjects": derive.subjects(row.get("subject")),
    })


@main_blueprint.route("/api/latest", methods=["GET"])
def get_latest():
    results = get_latest_scans()
    return results

@main_blueprint.route("/api/ask", methods=['POST'])
def get_ai_response():
    data, error = _json_object()
    if error:
        return error

    question, problem = _clean_question(data.get('question'))
    if problem:
        return jsonify({"success": False, "response": problem}), 400

    scan_id, problem = _clean_scan_id(data.get('scan_id'), "scan_id")
    if problem:
        return jsonify({"success": False, "response": problem}), 400

    host_data = get_scan(scan_id)
    if host_data is None:
        # Without this the model was handed "null" and duly answered that the
        # data was all empty, which reads as a scan result rather than a missing
        # record. /api/host already 404s for the same case.
        return jsonify({"success": False, "response": "Scan not found"}), 404

    # Answered by the local Ollama model, so there is no API key to set.
    return get_ai_overview(question, host_data)


@main_blueprint.route("/api/ask/stream", methods=["POST"])
def get_ai_response_stream():
    """Same answer as /api/ask, delivered as it is written.

    The model takes tens of seconds on CPU, so waiting for the whole reply means
    a spinner and nothing else. This sends newline-delimited JSON - one
    {"token": "..."} per piece, a final {"done": true} - which the browser reads
    incrementally. /api/ask stays for callers that just want the finished text.
    """
    data, error = _json_object()
    if error:
        return error

    question, problem = _clean_question(data.get("question"))
    if problem:
        return jsonify({"success": False, "response": problem}), 400

    scan_id, problem = _clean_scan_id(data.get("scan_id"), "scan_id")
    if problem:
        return jsonify({"success": False, "response": problem}), 400

    host_data = get_scan(scan_id)
    if host_data is None:
        return jsonify({"success": False, "response": "Scan not found"}), 404

    # Not stream_with_context: it keeps the request context alive until the
    # generator is exhausted, so close_db never fires and the sqlite handle in
    # `g` stays open for the whole 30-180s generation. Nothing in generate()
    # touches the request - question and host_data are already in hand.
    def generate():
        # Errors reach the client as a token, because the 200 is already sent.
        for ok, piece in stream_ai_overview(question, host_data):
            yield json.dumps({"token": piece} if ok else {"error": piece}) + "\n"
            if not ok:
                return
        yield json.dumps({"done": True}) + "\n"

    return Response(
        generate(),
        mimetype="application/x-ndjson",
        # Without this a reverse proxy may buffer the whole response and undo
        # the point of streaming.
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )



@main_blueprint.route('/')
def home():
    return jsonify({
        "status": "running",
        "endpoints": {
            "/api/check": "POST - Check SSL/TLS configuration",
            "/api/scans": "GET - Get all scans",
            "/api/ask": "POST - Ask AI",
            "/api/ask/stream": "POST - Ask AI, streamed",
            "/api/latest": "GET = Get latest scans for each host"
        }
    })
