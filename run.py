import eventlet
eventlet.monkey_patch()

import os
import sys
import secrets

# Fix encoding issues on Windows
if sys.platform.startswith('win'):
    import codecs
    sys.stdout = codecs.getwriter('utf-8')(sys.stdout.buffer)
    sys.stderr = codecs.getwriter('utf-8')(sys.stderr.buffer)

from flask import Flask, session, redirect, url_for, flash, request, jsonify
from flask_socketio import SocketIO
from config import config
from app.routes.dashboard import bp as dashboard_bp
from app.routes.events import bp as events_bp, set_socketio
from app.routes.auth import bp as auth_bp
from app.routes.stud_profiling import bp as stud_profiling_bp
from app.database import init_database

def create_app(config_name='default'):
    app = Flask(__name__)
    app.config.from_object(config[config_name])
    app.config["SESSION_BOOT_TOKEN"] = secrets.token_hex(16)
    
    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
    
    # Initialize database with optimized settings
    init_database()
    
    socketio = SocketIO(app, cors_allowed_origins="*")
    set_socketio(socketio)
    
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(events_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(stud_profiling_bp)

    @app.before_request
    def enforce_session_after_restart():
        endpoint = request.endpoint or ""
        if endpoint == "auth.login" or endpoint.startswith("static") or ".static" in endpoint:
            return
        if "user_id" not in session:
            return
        if session.get("login_boot_token") == app.config.get("SESSION_BOOT_TOKEN"):
            return
        session.clear()
        wants_json = (
            request.is_json
            or request.headers.get("X-Requested-With") == "XMLHttpRequest"
            or "application/json" in request.headers.get("Accept", "")
        )
        if wants_json:
            return jsonify({"error": "Session expired. Please log in again."}), 401
        flash("⚠️ Session expired. Please log in again.", "warning")
        return redirect(url_for("auth.login"))
    
    return app, socketio

if __name__ == "__main__":
    app, socketio = create_app()
    socketio.run(app, host="127.0.0.1", port=5050, debug=True)
