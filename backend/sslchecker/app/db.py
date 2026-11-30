import sqlite3
from flask import current_app, g, jsonify
from datetime import datetime

from . import derive

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(
            current_app.config['DATABASE'],
            detect_types=sqlite3.PARSE_DECLTYPES
        )
        g.db.row_factory = sqlite3.Row
    return g.db


def close_db(e=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()
    return


# Columns added after the first release. The schema file creates them for a new
# database; an existing one is migrated in place, because every deployment has a
# scans.db on a volume that schema.sql never reaches again.
ADDED_COLUMNS = {
    # The port was accepted by /api/scan, used for the scan and then thrown
    # away, so /api/host answered a hardcoded 443 for every host - a scan of
    # :8443 was indistinguishable from one of :443. NULL for the rows written
    # before this column existed, which the UI renders as "Unknown".
    "port": "INTEGER",
}


def init_db():
    db = get_db()

    # CREATE TABLE IF NOT EXISTS, so this is safe on an existing database and
    # also repairs one whose file exists without the table in it.
    with current_app.open_resource("./schema.sql") as f:
        db.executescript(f.read().decode('utf-8'))

    existing = {row[1] for row in db.execute("PRAGMA table_info(scans)")}
    for column, column_type in ADDED_COLUMNS.items():
        if column not in existing:
            db.execute(f"ALTER TABLE scans ADD COLUMN {column} {column_type}")
    db.commit()


def init_app(app):
    app.teardown_appcontext(close_db)


def insert_scan_result(
    host, port, server_type, ssl_version, cipher, header_values, key_type, key_size,
    serial_number, subject, issuer, valid_until, expires_in, has_expired, status,
    rsa_modulus_n, rsa_modulus_e, protocols, ai_analysis, weak_ciphers, sslv3_supported, tls1_supported, tls1_1_supported, heartbleed
):
    db = get_db()
    cursor = db.cursor()

    query = '''
    INSERT INTO scans (
        host, port, server_type, ssl_version, cipher, header_values, key_type, key_size,
        serial_number, subject, issuer, valid_until, expires_in,
        has_expired, scan_month, status, rsa_modulus_n, rsa_modulus_e, protocols, ai_analysis, weak_ciphers, sslv3_supported, tls1_supported, tls1_1_supported, heartbleed
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    '''

    scan_date = datetime.now()
    month_number = scan_date.month

    cursor.execute(query, (
        host,
        port,
        server_type,
        ssl_version,
        cipher,
        header_values,
        key_type,
        key_size,
        serial_number,
        subject,
        issuer,
        valid_until,
        expires_in,
        has_expired,
        month_number,
        status,
        rsa_modulus_n,
        rsa_modulus_e,
        protocols,
        ai_analysis,
        weak_ciphers,
        sslv3_supported,
        tls1_supported,
        tls1_1_supported,
        heartbleed,
    ))

    db.commit()
    db.close()

    return


def get_scans():
    db = get_db()
    cursor = db.cursor()

    cursor.execute("SELECT * FROM scans ORDER BY id DESC")
    scans = cursor.fetchall()

    # derive.list_row adds the fields the host list and the analytics dashboard
    # read - vulnerable, server, date, port - which the raw row does not have
    # under those names. Returning the raw row is what made every host render
    # as "Secure".
    return jsonify([derive.list_row(row) for row in scans])


def get_latest_scans():
    db = get_db()
    cursor = db.cursor()

    cursor.execute(
        """SELECT * 
            FROM scans s
            WHERE (s.host, s.scan_date) IN (
                SELECT host, MAX(scan_date)
                FROM scans
                GROUP BY host
            )
        """
    )

    scans = cursor.fetchall()

    return jsonify([derive.list_row(row) for row in scans])


def get_scan(scan_id):
    db = get_db()
    cursor = db.cursor()

    cursor.execute("SELECT * FROM scans WHERE id=?", (scan_id, ))

    result = cursor.fetchone()

    if result is None:
        return None

    # The strftime that used to stand here was guarded by `'scan_date' in
    # result`, which on a sqlite3.Row tests the row's values rather than its
    # keys and so was never true: /api/host emitted the raw datetime, which
    # jsonify renders as "Mon, 09 Nov 2026 12:00:00 GMT", while /api/scans
    # emitted "2026-11-09 12:00:00" for the same scan. Both are formatted in
    # derive.scan_date now.
    return dict(result)

