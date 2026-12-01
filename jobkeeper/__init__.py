"""Job Keeper application package.

create_app() builds and configures the Flask app. This is the "app factory"
pattern: instead of one global app, a function makes one. Tests use it to
make a fresh app with a throwaway database each time.
"""
import os
import secrets

from flask import Flask, g, session

from . import applications, auth, job_search, resume
from .db import get_db, init_db
from .security import check_csrf, get_csrf_token

# The project folder (one level above this package). templates/, static/,
# the database file, and instance/ all live there.
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_secret_key(instance_path):
    """Return the key Flask uses to sign session cookies.

    Uses the SECRET_KEY environment variable if set (do this when you put
    the site online). Otherwise it makes a random key once and saves it in
    instance/secret_key, which .gitignore keeps out of GitHub.
    """
    configured_key = os.environ.get("SECRET_KEY")
    if configured_key:
        return configured_key

    os.makedirs(instance_path, exist_ok=True)
    key_path = os.path.join(instance_path, "secret_key")
    try:
        # "x" mode only creates the file if it doesn't exist yet
        with open(key_path, "x", encoding="utf-8") as key_file:
            key_file.write(secrets.token_hex(32))
    except FileExistsError:
        pass

    with open(key_path, "r", encoding="utf-8") as key_file:
        secret_key = key_file.read().strip()
    if not secret_key:
        raise RuntimeError(f"The Flask secret key file is empty: {key_path}")
    return secret_key


def create_app(test_config=None):
    app = Flask(
        __name__,
        template_folder=os.path.join(PROJECT_ROOT, "templates"),
        static_folder=os.path.join(PROJECT_ROOT, "static"),
        instance_path=os.path.join(PROJECT_ROOT, "instance"),
    )

    # ---- Settings ----
    app.config.update(
        DATABASE=os.path.join(PROJECT_ROOT, "job_tracker.db"),
        UPLOAD_FOLDER=os.path.join(PROJECT_ROOT, "static", "avatars"),
        MAX_CONTENT_LENGTH=5 * 1024 * 1024,   # reject uploads over 5 MB
        SESSION_COOKIE_HTTPONLY=True,         # JavaScript can't read the login cookie
        SESSION_COOKIE_SAMESITE="Lax",        # other sites can't send it with their forms
    )
    if test_config:
        app.config.update(test_config)        # tests override DATABASE, SECRET_KEY, ...
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = load_secret_key(app.instance_path)
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    # ---- Routes, grouped by feature ----
    app.register_blueprint(auth.bp)
    app.register_blueprint(applications.bp)
    app.register_blueprint(job_search.bp)
    app.register_blueprint(resume.bp)

    # ---- Runs before every request ----
    @app.before_request
    def load_user_and_check_csrf():
        # Look up the logged-in user once so every template can show the
        # sidebar profile without each route fetching it again.
        g.user = None
        if "user_id" in session:
            with get_db() as db:
                g.user = db.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
            if g.user is None:      # user was deleted: log them out
                session.clear()
        return check_csrf()         # returning a response here stops the request

    # ---- Values every template can use ----
    @app.context_processor
    def template_helpers():
        return {"csrf_token": get_csrf_token, "current_user": g.get("user")}

    with app.app_context():
        init_db()

    return app
