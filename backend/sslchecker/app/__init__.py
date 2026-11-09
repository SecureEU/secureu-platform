import os

from flask import Flask, jsonify
from flask_cors import CORS
from werkzeug.exceptions import HTTPException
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
    CORS(app, supports_credentials=True)

    @app.errorhandler(HTTPException)
    def json_http_error(error):
        """Every route answers JSON, so the errors Werkzeug raises before a view
        runs - 404, 405, 413, 415, a malformed JSON body - should too. An HTML
        error page is not something a JSON client can report."""
        return jsonify({"error": error.description, "status": error.code}), error.code

    app.register_blueprint(main_blueprint)

    from . import db
    db.init_app(app)

    with app.app_context():
        db.init_db()

    return app


