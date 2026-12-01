"""Accounts: sign up, log in, log out, and the account settings page.

A Blueprint is a group of related routes. app.py-style @app.route becomes
@bp.route here, and create_app() in __init__.py plugs the blueprint in.
Route names get the blueprint as a prefix, e.g. url_for("auth.login").
"""
import os
import secrets

from flask import Blueprint, current_app, redirect, render_template, request, session, url_for
from werkzeug.utils import secure_filename

from .db import get_db
from .security import login_required, password_hash, verify_password

bp = Blueprint("auth", __name__)


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if "user_id" in session:
        return redirect(url_for("applications.home"))
    error = None
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if len(name) < 2:
            error = "Please enter your name."
        elif "@" not in email:
            error = "Please enter a valid email address."
        elif len(password) < 8:
            error = "Password must be at least 8 characters."
        else:
            with get_db() as db:
                existing = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
                if existing:
                    error = "An account with that email already exists."
                else:
                    cursor = db.execute(
                        "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
                        (name, email, password_hash(password)),
                    )
                    session.clear()
                    session["user_id"] = cursor.lastrowid
                    session["user_name"] = name
                    return redirect(url_for("applications.home"))
    return render_template("auth.html", mode="signup", error=error)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("applications.home"))
    error = None
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        with get_db() as db:
            user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if not user or not verify_password(password, user["password_hash"]):
            error = "Email or password is incorrect."
        else:
            session.clear()
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            return redirect(url_for("applications.home"))
    return render_template("auth.html", mode="login", error=error)


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    message = None
    error = None
    with get_db() as db:
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            phone = request.form.get("phone", "").strip()
            location = request.form.get("location", "").strip()
            headline = request.form.get("headline", "").strip()
            website = request.form.get("website", "").strip()
            linkedin = request.form.get("linkedin", "").strip()
            new_password = request.form.get("new_password", "")
            if len(name) < 2:
                error = "Please enter your full name."
            elif "@" not in email:
                error = "Please enter a valid email address."
            else:
                existing = db.execute("SELECT id FROM users WHERE email = ? AND id != ?", (email, session["user_id"])).fetchone()
                if existing:
                    error = "That email address is already in use."
                else:
                    profile_picture = None
                    upload = request.files.get("profile_picture")
                    if upload and upload.filename:
                        extension = upload.filename.rsplit(".", 1)[-1].lower() if "." in upload.filename else ""
                        if extension not in {"png", "jpg", "jpeg", "webp"}:
                            error = "Profile pictures must be PNG, JPG, JPEG, or WEBP."
                        else:
                            filename = f"user-{session['user_id']}-{secrets.token_hex(6)}.{extension}"
                            filename = secure_filename(filename)
                            upload.save(os.path.join(current_app.config["UPLOAD_FOLDER"], filename))
                            profile_picture = filename
                    if not error:
                        fields = (
                            "name = ?, email = ?, phone = ?, location = ?, headline = ?, website = ?, linkedin = ?"
                        )
                        values = [name, email, phone, location, headline, website, linkedin]
                        if profile_picture:
                            fields += ", profile_picture = ?"
                            values.append(profile_picture)
                        if new_password:
                            if len(new_password) < 8:
                                error = "New password must be at least 8 characters."
                            else:
                                fields += ", password_hash = ?"
                                values.append(password_hash(new_password))
                        if not error:
                            values.append(session["user_id"])
                            db.execute(f"UPDATE users SET {fields} WHERE id = ?", values)
                            session["user_name"] = name
                            message = "Your account has been updated."
        user = db.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    return render_template("account.html", user=user, message=message, error=error, active_page="account")

