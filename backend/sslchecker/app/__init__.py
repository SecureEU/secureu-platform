import os

from flask import Flask, jsonify
from flask_cors import CORS
from werkzeug.exceptions import HTTPException

import platform_auth

from .routes import main_blueprint


def create_app():
    app = Flask(__name__)
    # No route here takes more than a hostname, a scan id and a question, and a
    # body larger than this is either a mistake or an attempt to make the service
    # chew through megabytes. Werkzeug refuses the request with a 413 before any
    # view runs.
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
    # Default to a path the compose file mounts a volume on. It used to be a
    # bare relative filename inside the image, so every container rebuild threw
    # away the entire scan history.
    db_path = os.getenv("SSLCHECKER_DB", "/data/scans.db")
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    app.config["DATABASE"] = db_path
    # Explicit origins, never "*". SSLChecker.js sends credentials: 'include',
    # and a wildcard origin paired with credentials is reachable from any page
    # the operator's browser has open. DASHBOARD_ORIGIN comes from start.sh.
    CORS(
        app,
        origins=platform_auth.dashboard_origins(),
        supports_credentials=True,
        allow_headers=["Authorization", "Content-Type", "ngrok-skip-browser-warning"],
    )

    @app.errorhandler(HTTPException)
    def json_http_error(error):
        """Every route answers JSON, so the errors Werkzeug raises before a view
        runs - 404, 405, 413, 415, a malformed JSON body - should too. An HTML
        error page is not something a JSON client can report."""
        return jsonify({"error": error.description, "status": error.code}), error.code

    app.register_blueprint(main_blueprint)

    # Default-deny every view. Named by view function, not by path: check_ssl is
    # served at both /api/scan and /api/check, and gating one URL would leave
    # the other open.
    #
    # Admin-only, per the contract's "resource-spending" clause:
    #   check_ssl              - spends time and network on a scan
    #   get_ai_response        - drives the local LLM, 30-180s of CPU
    #   get_ai_response_stream - the same model, streamed; gating only the
    #                            streaming one would be a bypass by URL
    #
    # Nothing is exempt: this service has no health endpoint, and `/` lists the
    # API surface rather than reporting liveness.
    platform_auth.install_flask_auth(
        app,
        "sslchecker",
        admin_views=("check_ssl", "get_ai_response", "get_ai_response_stream"),
    )

    from . import db
    db.init_app(app)

    with app.app_context():
        db.init_db()

    return app


