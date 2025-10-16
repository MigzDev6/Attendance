from flask import Blueprint, render_template, request, redirect, url_for, flash, session, current_app
from werkzeug.security import generate_password_hash, check_password_hash
import sqlite3
from functools import wraps

bp = Blueprint("auth", __name__, template_folder="../templates")

DB_PATH = "osas_attendance.db"

def get_db_connection():
    conn = sqlite3.connect(DB_PATH, timeout=30)  # 30 second timeout
    conn.row_factory = sqlite3.Row
    # Enable WAL mode for better concurrency
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")  # 30 second busy timeout
    return conn

# ---------------------------
# Decorator to require login
# ---------------------------
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if "user_id" not in session:
            flash("⚠️ Please log in to access this page.", "warning")
            return redirect(url_for("auth.login"))
        return f(*args, **kwargs)
    return decorated_function

# --- Login ---
@bp.route("/", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()
        user_type = request.form.get("user_type")

        # Track failed attempts in session
        if "failed_attempts" not in session:
            session["failed_attempts"] = 0

        # If already 3 fails -> redirect to empty page
        if session["failed_attempts"] >= 3:
            return redirect(url_for("auth.locked"))

        if not username or not password:
            flash("⚠️ Please fill in all fields!", "warning")
            return redirect(url_for("auth.login"))

        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT * FROM user_accounts WHERE username=? AND user_type=?", (username, user_type))
        user = cur.fetchone()
        conn.close()

        if user and check_password_hash(user["password"], password):
            # Reset attempts after success
            session["failed_attempts"] = 0

            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["user_type"] = user["user_type"]
            session["login_boot_token"] = current_app.config.get("SESSION_BOOT_TOKEN")

            flash(f"✅ Welcome, {user['username']} ({user['user_type'].capitalize()})!", "success")
            return redirect(url_for("dashboard.home"))
        else:
            session["failed_attempts"] += 1
            flash("❌ Invalid username, password, or role!", "danger")

            # After 3 fails -> redirect to empty page
            if session["failed_attempts"] >= 3:
                return redirect(url_for("auth.locked"))

            return redirect(url_for("auth.login"))

    return render_template("login.html")


# --- Empty Page Route ---
@bp.route("/locked")
@login_required
def locked():
    return render_template("locked.html")

# --- Logout ---
@bp.route("/logout")
@login_required
def logout():
    session.clear()
    flash("✅ You have been logged out.", "success")
    return redirect(url_for("auth.login"))

# --- List & Create Accounts ---
@bp.route("/create_account", methods=["GET", "POST"])
@login_required
def create_account():
    # Only allow non-officers to access account management
    if session.get("user_type") == "officer":
        flash("❌ You do not have permission to access this page.", "danger")
        return redirect(url_for("dashboard.home"))

    conn = get_db_connection()
    cur = conn.cursor()

    if request.method == "POST":
        username = request.form.get("username").strip()
        password = request.form.get("password").strip()
        confirm_password = request.form.get("confirm_password").strip()
        user_type = request.form.get("user_type")

        # Check all fields
        if not all([username, password, confirm_password, user_type]):
            flash("⚠️ All fields are required!", "warning")
            conn.close()
            return redirect(url_for("auth.create_account"))

        # Password length check
        if len(password) < 8:
            flash("❌ Password must be at least 8 characters long!", "danger")
            conn.close()
            return redirect(url_for("auth.create_account"))

        # Password match check
        if password != confirm_password:
            flash("❌ Passwords do not match!", "danger")
            conn.close()
            return redirect(url_for("auth.create_account"))

        # Check if username already exists in user_accounts
        cur.execute("SELECT * FROM user_accounts WHERE username=?", (username,))
        existing = cur.fetchone()
        if existing:
            conn.close()
            flash("⚠️ Username already exists!", "warning")
            return redirect(url_for("auth.create_account"))

        # All good → create account
        hashed_pw = generate_password_hash(password)
        cur.execute(
            "INSERT INTO user_accounts (username, password, user_type) VALUES (?, ?, ?)",
            (username, hashed_pw, user_type),
        )
        conn.commit()
        conn.close()

        flash(f"✅ Account for {username} created successfully!", "success")
        return redirect(url_for("auth.create_account"))

    # fetch all accounts
    cur.execute("SELECT * FROM user_accounts ORDER BY id DESC")
    users = cur.fetchall()
    conn.close()

    return render_template("create_account.html", users=users)


# --- Update Account ---
@bp.route("/update_account/<int:user_id>", methods=["POST"])
@login_required
def update_account(user_id):
    if session.get("user_type") == "officer":
        flash("❌ You do not have permission to update accounts.", "danger")
        return redirect(url_for("dashboard.home"))

    username = request.form.get("username", "").strip()
    user_type = request.form.get("user_type")
    new_password = request.form.get("password", "").strip()
    confirm_password = request.form.get("confirm_password", "").strip()

    conn = get_db_connection()
    cur = conn.cursor()

    # Ensure username is unique among others
    cur.execute("SELECT 1 FROM user_accounts WHERE username=? AND id!=?", (username, user_id))
    existing = cur.fetchone()
    if existing:
        conn.close()
        flash("⚠️ Username already taken by another account!", "warning")
        return redirect(url_for("auth.create_account"))

    # If password fields provided, validate and update
    if new_password or confirm_password:
        if len(new_password) < 8:
            conn.close()
            flash("❌ Password must be at least 8 characters long!", "danger")
            return redirect(url_for("auth.create_account"))
        if new_password != confirm_password:
            conn.close()
            flash("❌ Passwords do not match!", "danger")
            return redirect(url_for("auth.create_account"))
        hashed_pw = generate_password_hash(new_password)
        cur.execute(
            "UPDATE user_accounts SET username=?, user_type=?, password=? WHERE id=?",
            (username, user_type, hashed_pw, user_id),
        )
    else:
        cur.execute(
            "UPDATE user_accounts SET username=?, user_type=? WHERE id=?",
            (username, user_type, user_id),
        )

    conn.commit()
    conn.close()

    flash("✏️ Account updated successfully!", "info")
    return redirect(url_for("auth.create_account"))

# --- Delete Account ---
@bp.route("/delete_account/<int:user_id>", methods=["POST"])
@login_required
def delete_account(user_id):
    if session.get("user_type") == "officer":
        flash("❌ You do not have permission to delete accounts.", "danger")
        return redirect(url_for("dashboard.home"))

    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM user_accounts WHERE id=?", (user_id,))
    conn.commit()
    conn.close()

    flash("🗑️ Account deleted successfully!", "danger")
    return redirect(url_for("auth.create_account"))

