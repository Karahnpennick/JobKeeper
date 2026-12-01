"""Security helpers: password hashing, login checks, and CSRF protection."""
import hashlib
import secrets
from functools import wraps

from flask import jsonify, redirect, request, session, url_for

# ---------------------------------------------------------------------------
# Passwords
# We never store the real password. We store a random "salt" plus the result
# of running password+salt through PBKDF2 260,000 times. To check a login we
# repeat that with the same salt and compare the results.
# ---------------------------------------------------------------------------


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 260000).hex()
    return f"{salt}${digest}"


def verify_password(password, stored_hash):
    try:
        salt, digest = stored_hash.split("$", 1)
    except ValueError:
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 260000).hex()
    # compare_digest takes the same time whether the first or last character
    # differs, so an attacker can't guess the hash one character at a time.
    return secrets.compare_digest(candidate, digest)


# ---------------------------------------------------------------------------
# Login required
# Put @login_required under a route to make it members-only. Pages redirect
# to the login screen; /api/ routes answer with a 401 JSON error instead,
# because JavaScript (not a person) is calling them.
# ---------------------------------------------------------------------------


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            if request.path.startswith("/api/"):
                return jsonify(error="Please log in"), 401
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)
    return wrapped


# ---------------------------------------------------------------------------
# CSRF protection
# CSRF = "cross-site request forgery": another website tricks your browser
# into submitting a form to Job Keeper while you're logged in. The fix: every
# form and API call must include a secret token that only our own pages know.
#
# - get_csrf_token() makes one random token per session and remembers it.
# - Templates put it in forms as a hidden input, and in a <meta> tag that
#   static/app.js reads and sends as the X-CSRFToken header on fetch() calls.
# - check_csrf() runs before every request that changes data (POST, PUT,
#   PATCH, DELETE) and rejects it if the token is missing or wrong.
# ---------------------------------------------------------------------------

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def get_csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


def check_csrf():
    if request.method not in UNSAFE_METHODS:
        return None  # reading data is always allowed
    expected = session.get("csrf_token")
    sent = request.form.get("csrf_token") or request.headers.get("X-CSRFToken")
    if expected and sent and secrets.compare_digest(expected, sent):
        return None  # token matches: let the request through
    message = "Your session expired. Refresh the page and try again."
    if request.path.startswith("/api/"):
        return jsonify(error=message), 400
    return message, 400
