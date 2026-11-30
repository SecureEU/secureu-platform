"""One derivation of the fields the UI reads, shared by the list and the detail
endpoint.

/api/scans used to return raw sqlite rows. A row has no `vulnerable`, `server`,
`date` or `port` column at all - the real names are `status`, `server_type` and
`scan_date` - so `hosts.filter(h => h.vulnerable)` in the frontend matched
nothing, every host in the table rendered "Secure" and the analytics pie read
"Secure 100%" whatever the scan had found. /api/host derived its own answer in
a separate expression. Both now come from here, so they cannot disagree.

The rule throughout this module: a check that did not run is None - "not
tested" - and never False. False is reserved for a scanner that looked and
found nothing wrong. A tool that reports a host as secure without having
checked it is worse than one that reports nothing.
"""

import ast
import json
import re
from datetime import datetime, timezone

# The one timestamp format both endpoints emit. /api/host used to serialise the
# raw datetime (jsonify renders it as "Mon, 09 Nov 2026 12:00:00 GMT") while
# /api/scans formatted it, because the `'scan_date' in result` guard in
# db.get_scan tested the row's *values*, not its keys, and so never fired.
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# Values that mean "this field was never filled in". Every column went through
# str() on the way into the database, so a missing value was stored as the
# literal four-character string "None" - which is truthy in JavaScript, and is
# what produced "None (None days remaining)" in the certificate panel.
_EMPTY_TEXT = {"", "none", "null", "nan"}

# nmap grades each cipher A (best) to F. Anything below A is what the stored
# weak_ciphers column has always meant; C and below is genuinely broken crypto.
_INSECURE_GRADES = {"C", "D", "E", "F"}

# nmap reports the key exchange of each cipher as e.g. "dh 1024", "ecdh_x25519"
# or "rsa 2048". Only finite-field Diffie-Hellman - "dh", not "ecdh" - is
# exposed to Logjam, and only below 2048 bits.
_DH_BITS_RE = re.compile(r"^dh\s+(\d+)\b")
_DH_RE = re.compile(r"^dh\b")
_MIN_SAFE_DH_BITS = 2048


def text(value):
    """A stored column as display text, or None when nothing was stored."""
    if value is None:
        return None
    value = str(value).strip()
    return None if value.lower() in _EMPTY_TEXT else value


def flag(value):
    """A stored BOOLEAN as a tri-state: True, False, or None for not tested."""
    return None if value is None else bool(value)


def scan_date(value):
    """The same string from every endpoint, whatever sqlite handed back."""
    if isinstance(value, datetime):
        return value.strftime(DATE_FORMAT)
    return text(value)


def _as_dict(value):
    """A column holding JSON text, as a dict - or None if it is not one."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return None
    return value if isinstance(value, dict) else None


def _rollup(*results):
    """True if any check found something, False only if every check ran."""
    if any(result is True for result in results):
        return True
    if any(result is None for result in results):
        return None
    return False


def _expiry(valid_until):
    """(days remaining, has expired), recomputed now rather than at scan time.

    Both values used to be read straight out of the row. They were written on
    the day of the scan and never recalculated, so row 1 of the shipped
    database still reports "39 days remaining" for a certificate that expired
    seven months ago.
    """
    if not valid_until:
        return None, None
    try:
        expires_at = datetime.fromisoformat(valid_until)
    except ValueError:
        return None, None
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    remaining = expires_at - datetime.now(timezone.utc)
    # timedelta.days floors towards minus infinity, so 23 hours left is 0 days
    # and an hour past expiry is -1. has_expired is taken from the sign of the
    # interval rather than from the floored day count, which used to report an
    # expired certificate as having "0 days remaining".
    return remaining.days, remaining.total_seconds() <= 0


def subjects(stored):
    """The certificate subject as [{"value": ...}].

    Written as json.dumps([[oid, value], ...]) now and as the Python repr of
    the same list before that, so both are read back here.
    """
    raw = text(stored)
    if not raw:
        return []
    components = None
    for parse in (json.loads, ast.literal_eval):
        try:
            components = parse(raw)
            break
        except (ValueError, SyntaxError, TypeError):
            continue
    if not isinstance(components, list):
        return [{"value": raw}]

    subjects = []
    for component in components:
        if isinstance(component, (list, tuple)) and len(component) == 2:
            subjects.append({"value": str(component[1])})
        elif component is not None:
            subjects.append({"value": str(component)})
    return subjects


def findings(row):
    """Every vulnerability check for a scan row, as True / False / None.

    Read from the cipher tables nmap stored for the scan, so an existing row
    gets the same treatment as a new one. When there are no cipher tables -
    nmap timed out, was not installed, or the host answered nothing - every
    cipher-derived answer is None. The route used to emit False for five of
    these checks unconditionally, and the UI drew five green "Safe" tiles for
    checks that had never run.
    """
    protocols = _as_dict(row.get("protocols")) or {}

    names, grades, kex_infos = [], [], []
    for ciphers in protocols.values():
        if not isinstance(ciphers, list):
            continue
        for cipher in ciphers:
            if not isinstance(cipher, dict):
                continue
            names.append(str(cipher.get("name") or "").upper())
            grade = str(cipher.get("strength") or "").strip().upper()
            if grade:
                grades.append(grade)
            kex = str(cipher.get("kex_info") or "").strip().lower()
            if kex:
                kex_infos.append(kex)

    tested = bool(names)
    versions = {version.upper() for version in protocols}

    def in_any_cipher(predicate):
        return any(predicate(name) for name in names) if tested else None

    # kex_info was captured by the same change that stopped the parser
    # discarding nmap's SSLv3 table, so its absence marks a scan taken while
    # SSLv3 was structurally untestable. Such a row cannot answer POODLE, and
    # must not answer it with "safe".
    predates_sslv3_support = tested and not kex_infos

    def offered(version):
        """Whether nmap listed a protocol version. Absence only means "not
        offered" if the enumeration produced something to look at."""
        return version in versions if tested else None

    # A stored True is a finding the scanner made and is kept whatever the
    # cipher tables say; a stored False is never allowed to manufacture a pass.
    def confirmed(derived, column):
        return True if row.get(column) else derived

    sslv3_offered = None if predates_sslv3_support else offered("SSLV3")
    weak_ciphers = None if not grades else any(grade != "A" for grade in grades)
    insecure_ciphers = None if not grades else any(
        grade in _INSECURE_GRADES for grade in grades
    )

    return {
        # Whether there was any cipher data to reason about at all.
        "ciphers_tested": tested,
        "rc4": in_any_cipher(lambda name: "RC4" in name),
        # 3DES and DES are the 64-bit block ciphers Sweet32 attacks. No AES
        # name contains "DES".
        "sweet32": in_any_cipher(lambda name: "DES" in name),
        # Export-grade RSA *key exchange*: the part before _WITH_. A name like
        # TLS_DHE_RSA_EXPORT_WITH_DES40_CBC_SHA contains both "EXPORT" and
        # "RSA" but its key exchange is DHE, which is Logjam's territory.
        "freak": in_any_cipher(
            lambda name: name.startswith(("TLS_RSA_EXPORT", "SSL_RSA_EXPORT"))
        ),
        "logjam": _logjam(tested, names, kex_infos),
        "poodle": confirmed(sslv3_offered, "sslv3_supported"),
        "beast": confirmed(offered("TLSV1.0"), "tls1_supported"),
        # Nothing in this scanner looks at TLS compression, which is what CRIME
        # exploits, so there is no honest answer to give - only "not tested".
        "crime": None,
        # Its own probe, not nmap's: check_heartbleed already returns None when
        # it could not complete a handshake.
        "heartbleed": flag(row.get("heartbleed")),
        "weak_ciphers": confirmed(weak_ciphers, "weak_ciphers"),
        "insecure_ciphers": insecure_ciphers,
        "vulnerable": _rollup(
            confirmed(weak_ciphers, "weak_ciphers"),
            flag(row.get("heartbleed")),
            confirmed(sslv3_offered, "sslv3_supported"),
        ),
    }


def _logjam(tested, names, kex_infos):
    """Logjam needs the Diffie-Hellman group size, not just the cipher name.

    Export-grade DHE is the textbook case and shows in the name, but the
    real-world one is a 1024-bit group, which nmap reports as kex_info "dh
    1024". Scans taken before kex_info was captured have no group size stored,
    so they answer None rather than claiming the host is safe.
    """
    if not tested:
        return None
    if any("EXPORT" in name and "DH" in name for name in names):
        return True
    sizes = [
        int(match.group(1))
        for match in (_DH_BITS_RE.match(kex) for kex in kex_infos)
        if match
    ]
    if sizes:
        return min(sizes) < _MIN_SAFE_DH_BITS
    if any(_DH_RE.match(kex) for kex in kex_infos):
        # Finite-field DH is offered but nmap gave no group size for it.
        return None
    if kex_infos:
        # Key exchange was reported for every cipher and none of it is
        # finite-field DH, so there is no group for Logjam to attack.
        return False
    return None


def scan(row):
    """The scan block: who was scanned, when, and the headline verdict."""
    status = row.get("status")
    return {
        "id": row.get("id"),
        "host": text(row.get("host")),
        # NULL for every scan taken before the port was stored. The detail
        # endpoint used to answer a hardcoded 443 for all of them.
        "port": row.get("port"),
        "server": text(row.get("server_type")),
        "date": scan_date(row.get("scan_date")),
        "vulnerable": findings(row)["vulnerable"],
        # "has_issues" means a check did not complete, not that a weakness was
        # found - that is what "vulnerable" is for.
        "has_issues": None if status is None else not status,
    }


def certificate(row):
    """The certificate block, with the expiry recomputed as of now."""
    valid_until = text(row.get("valid_until"))
    expires_in, has_expired = _expiry(valid_until)
    return {
        "ssl_version": text(row.get("ssl_version")),
        "cipher_suite": text(row.get("cipher")),
        "key_type": text(row.get("key_type")),
        "key_size": text(row.get("key_size")),
        "issuers": text(row.get("issuer")),
        "expire_date": valid_until,
        "expires_in": expires_in,
        "has_expired": has_expired,
        "serial_number": text(row.get("serial_number")),
    }


def list_row(row):
    """A row of /api/scans: the stored columns plus the derived fields, so the
    host list and the analytics dashboard read the same verdict the detail
    page does."""
    # dict() first: a sqlite3.Row indexes by name but has no .get, which is what
    # every function here uses.
    merged = dict(row)
    derived = {**scan(merged), **certificate(merged), **findings(merged)}
    merged["header_values"] = _as_dict(merged.get("header_values"))
    merged["scan_date"] = scan_date(merged.get("scan_date"))
    merged.update(derived)
    return merged
