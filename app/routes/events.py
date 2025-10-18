from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, session, send_file
from flask_socketio import SocketIO
import sqlite3
from datetime import datetime
import pandas as pd
import io

bp = Blueprint("event", __name__, template_folder="../templates")

DB_PATH = "osas_attendance.db"

# --------------------------
# SocketIO instance
# --------------------------
socketio = None  # placeholder, will be injected from app

def set_socketio(sio: SocketIO):
    global socketio
    socketio = sio

# --------------------------
# Helper function
# --------------------------
def get_db_connection():
    conn = sqlite3.connect(DB_PATH, timeout=30)  # 30 second timeout
    conn.row_factory = sqlite3.Row
    # Enable WAL mode for better concurrency
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")  # 30 second busy timeout
    return conn

# Ensure a column exists on the 'events' table; add as TEXT if missing
def ensure_event_column(column_name: str, cursor: sqlite3.Cursor):
    cursor.execute("PRAGMA table_info(events)")
    cols = [row[1] for row in cursor.fetchall()]
    if column_name not in cols:
        cursor.execute(f"ALTER TABLE events ADD COLUMN {column_name} TEXT")

# --------------------------
# SESSION CHECK DECORATOR
# --------------------------
def login_required(func):
    from functools import wraps
    @wraps(func)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            flash("⚠️ Please login first.", "warning")
            return redirect(url_for("auth.login"))
        return func(*args, **kwargs)
    return wrapper

# --------------------------
# Autocomplete Search for Students
# --------------------------
@bp.route("/search_students", methods=["GET"])
@login_required
def search_students():
    """Search students by USN or Name for autocomplete"""
    query = request.args.get("q", "").strip().lower()
    if not query or len(query) < 2:
        return jsonify([])
    
    conn = get_db_connection()
    cur = conn.cursor()
    
    # Search by USN or Name
    cur.execute("""
        SELECT usn, name, course, profile_picture
        FROM student_info 
        WHERE LOWER(usn) LIKE ? OR LOWER(name) LIKE ?
        ORDER BY name ASC
        LIMIT 10
    """, (f"%{query}%", f"%{query}%"))
    
    students = [{"usn": row["usn"], "name": row["name"], "course": row["course"], "profile_picture": row["profile_picture"]} for row in cur.fetchall()]
    conn.close()
    
    return jsonify(students)

# --------------------------
# Read Events
# --------------------------
@bp.route("/event")
@login_required
def event():
    conn = get_db_connection()
    cur = conn.cursor()
    ensure_event_column("session_slot", cur)
    ensure_event_column("time_out_start", cur)
    ensure_event_column("time_out_end", cur)
    cur.execute("SELECT * FROM events ORDER BY event_date DESC")
    rows = cur.fetchall()

    events = []
    for row in rows:
        event = dict(row)

        # Calculate attendance stats for this event - simplified and accurate
        cur.execute("""
            SELECT
                COUNT(CASE WHEN time_in IS NOT NULL AND time_in != '' AND time_in != 'Late' 
                           AND time_out IS NOT NULL AND time_out != '' THEN 1 END) AS attended,
                COUNT(CASE WHEN time_in = 'Late' THEN 1 END) AS late,
                COUNT(CASE WHEN time_in IS NOT NULL AND time_in != '' AND time_in != 'Late' 
                           AND (time_out IS NULL OR time_out = '') THEN 1 END) AS no_time_out,
                COUNT(*) AS total_present
            FROM event_attendance
            WHERE event_id = ?
        """, (event['id'],))
        stats_row = cur.fetchone()
        
        # Get total student count for absent calculation
        cur.execute("SELECT COUNT(*) as total_students FROM student_info")
        total_students = cur.fetchone()["total_students"]
        
        if stats_row:
            attended = stats_row["attended"] or 0
            late = stats_row["late"] or 0
            no_time_out = stats_row["no_time_out"] or 0
            total_present = stats_row["total_present"] or 0
            absent = max(0, total_students - total_present)
            
            stats = {
                "attended": attended,
                "late": late,
                "no_time_out": no_time_out,
                "absent": absent
            }
        else:
            stats = {"attended":0,"late":0,"no_time_out":0,"absent":total_students}

        # Debug print for stats and raw data
        print(f"Event {event['event_name']} (ID: {event['id']}):")
        print(f"  Raw stats: {dict(stats_row) if stats_row else 'No data'}")
        print(f"  Total students: {total_students}")
        print(f"  Final stats: {stats}")
        
        event["stats"] = stats
        events.append(event)

    conn.close()
    return render_template("events.html", events=events, user_name=session.get("username", "Officer"))

# --------------------------
# Get Events as JSON (for auto-refresh)
# --------------------------
@bp.route("/events_json")
@login_required
def get_events_json():
    conn = get_db_connection()
    cur = conn.cursor()
    ensure_event_column("session_slot", cur)
    ensure_event_column("time_out_start", cur)
    ensure_event_column("time_out_end", cur)
    cur.execute("SELECT id, event_name, event_date, semester, start_time, cutoff_time, session_slot, time_out_start, time_out_end FROM events ORDER BY event_date DESC")
    rows = cur.fetchall()
    
    events = []
    for row in rows:
        event = {
            "id": row["id"],
            "event_name": row["event_name"],
            "event_date": row["event_date"],
            "semester": row["semester"],
            "start_time": row["start_time"],
            "cutoff_time": row["cutoff_time"],
            "session_slot": row["session_slot"],
            "time_out_start": row["time_out_start"],
            "time_out_end": row["time_out_end"]
        }
        events.append(event)
    
    conn.close()
    return jsonify(events)

# --------------------------
# Create Event
# --------------------------
@bp.route("/add_event", methods=["POST"])
@login_required
def add_event():
    # Handle both form data and JSON
    if request.is_json:
        data = request.get_json()
        event_name = data.get("event_name")
        event_date = data.get("event_date")
        semester = data.get("semester")
        start_time = data.get("start_time")
        cutoff_time = data.get("cutoff_time")
        session_slot = data.get("session_slot")
        time_out_start = data.get("time_out_start")
        time_out_end = data.get("time_out_end")
    else:
        event_name = request.form.get("event_name")
        event_date = request.form.get("event_date")
        semester = request.form.get("semester")
        start_time = request.form.get("start_time")
        cutoff_time = request.form.get("cutoff_time")
        session_slot = request.form.get("session_slot")
        time_out_start = request.form.get("time_out_start")
        time_out_end = request.form.get("time_out_end")

    if not (event_name and event_date and semester and start_time and cutoff_time and session_slot and time_out_start and time_out_end):
        if request.is_json:
            return jsonify({"success": False, "message": "All fields are required."})
        flash("All fields are required.", "error")
        return redirect(url_for("event.event"))

    valid_sessions = {"Morning", "Afternoon", "Evening"}
    if session_slot not in valid_sessions:
        error_msg = "Invalid session selection."
        if request.is_json:
            return jsonify({"success": False, "message": error_msg})
        flash(error_msg, "error")
        return redirect(url_for("event.event"))

    # Validate time order: start must be before cutoff
    try:
        t_start = datetime.strptime(start_time, "%H:%M")
        t_cut = datetime.strptime(cutoff_time, "%H:%M")
        if t_start >= t_cut:
            if request.is_json:
                return jsonify({"success": False, "message": "Start time must be before cutoff time."})
            flash("Start time must be before cutoff time.", "error")
            return redirect(url_for("event.event"))
        t_out_start = datetime.strptime(time_out_start, "%H:%M")
        t_out_end = datetime.strptime(time_out_end, "%H:%M")
        if t_out_start >= t_out_end:
            if request.is_json:
                return jsonify({"success": False, "message": "Time-out window must end after it starts."})
            flash("Time-out window must end after it starts.", "error")
            return redirect(url_for("event.event"))
    except Exception:
        if request.is_json:
            return jsonify({"success": False, "message": "Invalid time format."})
        flash("Invalid time format.", "error")
        return redirect(url_for("event.event"))

    conn = get_db_connection()
    cur = conn.cursor()
    ensure_event_column("start_time", cur)
    ensure_event_column("session_slot", cur)
    ensure_event_column("time_out_start", cur)
    ensure_event_column("time_out_end", cur)
    cur.execute(
        "INSERT INTO events (event_name, event_date, semester, start_time, cutoff_time, session_slot, time_out_start, time_out_end) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (event_name, event_date, semester, start_time, cutoff_time, session_slot, time_out_start, time_out_end)
    )
    conn.commit()
    new_id = cur.lastrowid
    conn.close()

    event_data = {
        "id": new_id,
        "event_name": event_name,
        "event_date": event_date,
        "semester": semester,
        "start_time": start_time,
        "cutoff_time": cutoff_time,
        "session_slot": session_slot,
        "time_out_start": time_out_start,
        "time_out_end": time_out_end
    }

    # Compute initial stats and include them so clients can display immediately
    conn2 = get_db_connection()
    cur2 = conn2.cursor()
    try:
        cur2.execute("SELECT COUNT(*) FROM student_info")
        row = cur2.fetchone()
        total_students = row[0] if row else 0
    except sqlite3.Error:
        total_students = 0
    conn2.close()

    event_data["stats"] = {"attended": 0, "late": 0, "no_time_out": 0, "absent": total_students}

    # Emit to all clients
    if socketio:
        socketio.emit("event_added", event_data)

    if request.is_json:
        return jsonify({"success": True, "message": "Event created successfully!", "event": event_data})
    
    flash("Event created successfully!", "success")
    return redirect(url_for("event.event"))

# --------------------------
# Update Event
# --------------------------
@bp.route("/update_event/<int:event_id>", methods=["POST"])
@login_required
def update_event(event_id):
    # Handle both form data and JSON
    if request.is_json:
        data = request.get_json()
        event_name = data.get("event_name")
        event_date = data.get("event_date")
        semester = data.get("semester")
        start_time = data.get("start_time")
        cutoff_time = data.get("cutoff_time")
        session_slot = data.get("session_slot")
        time_out_start = data.get("time_out_start")
        time_out_end = data.get("time_out_end")
    else:
        event_name = request.form.get("event_name")
        event_date = request.form.get("event_date")
        semester = request.form.get("semester")
        start_time = request.form.get("start_time")
        cutoff_time = request.form.get("cutoff_time")  # still HH:MM 24-hour
        session_slot = request.form.get("session_slot")
        time_out_start = request.form.get("time_out_start")
        time_out_end = request.form.get("time_out_end")

    if not (event_name and event_date and semester and start_time and cutoff_time and session_slot and time_out_start and time_out_end):
        if request.is_json:
            return jsonify({"success": False, "message": "All fields are required."})
        flash("All fields are required.", "error")
        return redirect(url_for("event.event"))

    valid_sessions = {"Morning", "Afternoon", "Evening"}
    if session_slot not in valid_sessions:
        error_msg = "Invalid session selection."
        if request.is_json:
            return jsonify({"success": False, "message": error_msg})
        flash(error_msg, "error")
        return redirect(url_for("event.event"))

    try:
        t_start = datetime.strptime(start_time, "%H:%M")
        t_cut = datetime.strptime(cutoff_time, "%H:%M")
        if t_start >= t_cut:
            if request.is_json:
                return jsonify({"success": False, "message": "Start time must be before cutoff time."})
            flash("Start time must be before cutoff time.", "error")
            return redirect(url_for("event.event"))
        t_out_start = datetime.strptime(time_out_start, "%H:%M")
        t_out_end = datetime.strptime(time_out_end, "%H:%M")
        if t_out_start >= t_out_end:
            if request.is_json:
                return jsonify({"success": False, "message": "Time-out window must end after it starts."})
            flash("Time-out window must end after it starts.", "error")
            return redirect(url_for("event.event"))
    except Exception:
        if request.is_json:
            return jsonify({"success": False, "message": "Invalid time format."})
        flash("Invalid time format.", "error")
        return redirect(url_for("event.event"))

    conn = get_db_connection()
    cur = conn.cursor()
    ensure_event_column("start_time", cur)
    ensure_event_column("session_slot", cur)
    ensure_event_column("time_out_start", cur)
    ensure_event_column("time_out_end", cur)
    cur.execute(
        "UPDATE events SET event_name=?, event_date=?, semester=?, start_time=?, cutoff_time=?, session_slot=?, time_out_start=?, time_out_end=? WHERE id=?",
        (event_name, event_date, semester, start_time, cutoff_time, session_slot, time_out_start, time_out_end, event_id)
    )
    conn.commit()
    conn.close()

    event_data = {
        "id": event_id,
        "event_name": event_name,
        "event_date": event_date,
        "semester": semester,
        "start_time": start_time,
        "cutoff_time": cutoff_time,
        "session_slot": session_slot,
        "time_out_start": time_out_start,
        "time_out_end": time_out_end
    }

    if socketio:
        socketio.emit("event_updated", event_data)

    if request.is_json:
        return jsonify({"success": True, "message": "Event updated successfully!", "event": event_data})
    
    flash("Event updated successfully!", "success")
    return redirect(url_for("event.event"))

# --------------------------
# Delete Event
# --------------------------
@bp.route("/delete_event/<int:event_id>", methods=["POST"])
@login_required
def delete_event(event_id):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT event_name FROM events WHERE id=?", (event_id,))
    event = cur.fetchone()
    if not event:
        conn.close()
        if request.is_json:
            return jsonify({"success": False, "message": "Event not found."})
        flash("Event not found.", "error")
        return redirect(url_for("event.event"))

    cur.execute("DELETE FROM events WHERE id=?", (event_id,))
    conn.commit()
    conn.close()

    if socketio:
        socketio.emit("event_deleted", {"id": event_id})

    if request.is_json:
        return jsonify({"success": True, "message": "Event deleted successfully!"})
    
    flash("Event deleted successfully!", "success")
    return redirect(url_for("event.event"))

# --------------------------
# View Attendance Page
# --------------------------
@bp.route("/attendance/<int:event_id>")
@login_required
def view_attendance(event_id):
    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("SELECT * FROM events WHERE id=?", (event_id,))
    event = cur.fetchone()
    if not event:
        conn.close()
        flash("Event not found.", "error")
        return redirect(url_for("event.event"))

    event = dict(event)

    cur.execute("""
        SELECT ea.*, si.name, si.course, si.profile_picture
        FROM event_attendance ea
        LEFT JOIN student_info si ON ea.usn = si.usn
        WHERE ea.event_id=?
        ORDER BY ea.date ASC
    """, (event_id,))
    attendance = [dict(row) for row in cur.fetchall()]
    # Fetch full student list for manual entry validation/autocomplete
    cur.execute("SELECT usn, name, course, profile_picture FROM student_info ORDER BY name ASC")
    students = [dict(row) for row in cur.fetchall()]
    conn.close()

    return render_template(
        "event_attendance.html",
        event=event,
        attendance=attendance,
        students=students,
        event_id=event['id'],
        user_name=session.get("username", "Officer")
    )

# --------------------------
# Scan Attendance (Real-time)
# --------------------------
@bp.route("/scan_attendance", methods=["POST"])
@login_required
def scan_attendance():
    global socketio
    data = request.get_json()
    if not data or "barcode" not in data or "action" not in data or "event_id" not in data:
        return jsonify({"error": "Missing required fields"}), 400

    barcode = data["barcode"].strip()
    action = data["action"].strip()
    event_id = data["event_id"]

    conn = get_db_connection()
    cur = conn.cursor()

    # Validate student - Include profile picture
    cur.execute("SELECT usn, name, course, profile_picture FROM student_info WHERE usn=?", (barcode,))
    student = cur.fetchone()
    if not student:
        conn.close()
        return jsonify({"error": "Student not found"}), 404

    # Get event details
    ensure_event_column("start_time", cur)
    ensure_event_column("time_out_start", cur)
    ensure_event_column("time_out_end", cur)
    cur.execute("SELECT event_date, start_time, cutoff_time, time_out_start, time_out_end FROM events WHERE id=?", (event_id,))
    event = cur.fetchone()
    if not event:
        conn.close()
        return jsonify({"error": "Event not found"}), 404

    now = datetime.now()
    current_time_str = now.strftime("%H:%M")  # store as 24-hour for consistency
    today = now.strftime("%Y-%m-%d")

    event_date_str = event["event_date"]
    try:
        event_date = datetime.strptime(event_date_str, "%Y-%m-%d").date() if event_date_str else None
    except ValueError:
        event_date = None

    attendance_date = event_date_str if event_date_str else now.strftime("%Y-%m-%d")

    start_time_str = event["start_time"]
    cutoff_time_str = event["cutoff_time"]
    time_out_start_str = event["time_out_start"]
    time_out_end_str = event["time_out_end"]
    start_time_formatted = None
    cutoff_time_formatted = None
    time_out_start_formatted = None
    time_out_end_formatted = None
    before_start = False
    after_cutoff = False
    before_time_out_window = False
    after_time_out_window = False

    if event_date:
        if now.date() < event_date:
            before_start = True
            before_time_out_window = True
        elif now.date() > event_date:
            after_cutoff = True
            after_time_out_window = True

    if start_time_str:
        try:
            start_dt_obj = datetime.strptime(start_time_str, "%H:%M")
            start_dt_time = start_dt_obj.time()
            start_time_formatted = start_dt_obj.strftime("%I:%M %p").lstrip('0')
            if event_date:
                start_dt = datetime.combine(event_date, start_dt_time)
            else:
                start_dt = now.replace(hour=start_dt_time.hour, minute=start_dt_time.minute, second=0, microsecond=0)
            if not before_start and now < start_dt:
                before_start = True
        except ValueError:
            start_time_formatted = None

    if cutoff_time_str:
        try:
            cutoff_dt_obj = datetime.strptime(cutoff_time_str, "%H:%M")
            cutoff_dt_time = cutoff_dt_obj.time()
            cutoff_time_formatted = cutoff_dt_obj.strftime("%I:%M %p").lstrip('0')
            if event_date:
                cutoff_dt = datetime.combine(event_date, cutoff_dt_time)
            else:
                cutoff_dt = now.replace(hour=cutoff_dt_time.hour, minute=cutoff_dt_time.minute, second=0, microsecond=0)
            if not after_cutoff and now > cutoff_dt:
                after_cutoff = True
        except ValueError:
            cutoff_time_formatted = None

    if time_out_start_str:
        try:
            timeout_start_obj = datetime.strptime(time_out_start_str, "%H:%M")
            timeout_start_time = timeout_start_obj.time()
            time_out_start_formatted = timeout_start_obj.strftime("%I:%M %p").lstrip('0')
            if event_date:
                timeout_start_dt = datetime.combine(event_date, timeout_start_time)
            else:
                timeout_start_dt = now.replace(hour=timeout_start_time.hour, minute=timeout_start_time.minute, second=0, microsecond=0)
            if not before_time_out_window and now < timeout_start_dt:
                before_time_out_window = True
        except ValueError:
            time_out_start_formatted = None

    if time_out_end_str:
        try:
            timeout_end_obj = datetime.strptime(time_out_end_str, "%H:%M")
            timeout_end_time = timeout_end_obj.time()
            time_out_end_formatted = timeout_end_obj.strftime("%I:%M %p").lstrip('0')
            if event_date:
                timeout_end_dt = datetime.combine(event_date, timeout_end_time)
            else:
                timeout_end_dt = now.replace(hour=timeout_end_time.hour, minute=timeout_end_time.minute, second=0, microsecond=0)
            if not after_time_out_window and now > timeout_end_dt:
                after_time_out_window = True
        except ValueError:
            time_out_end_formatted = None

    # Check existing record
    cur.execute(
        "SELECT * FROM event_attendance WHERE usn=? AND event_id=? AND date=?",
        (barcode, event_id, attendance_date)
    )
    record = cur.fetchone()

    if action == "time_in":
        if before_start:
            conn.close()
            if event_date and now.date() < event_date:
                start_label = f" on {event_date.strftime('%B %d, %Y')}" if event_date else ""
                schedule = start_time_formatted or "the scheduled start time"
                return jsonify({"error": f"Attendance opens{start_label} at {schedule}."}), 400
            schedule = start_time_formatted or "the scheduled start time"
            return jsonify({"error": f"Attendance has not started yet. Time-in begins at {schedule}."}), 400
        if after_cutoff:
            conn.close()
            if event_date and now.date() > event_date:
                cutoff_label = cutoff_time_formatted or "the scheduled cutoff time"
                return jsonify({"error": f"Attendance for this event closed on {event_date.strftime('%B %d, %Y')} at {cutoff_label}."}), 400
            cutoff_label = cutoff_time_formatted or "the scheduled cutoff time"
            return jsonify({"error": f"Attendance cutoff time reached at {cutoff_label}."}), 400
        if record:
            conn.close()
            if record["time_out"]:
                return jsonify({"error": "Student already completed both time in and time out for this event."}), 400
            return jsonify({"error": "Student already timed in. Switch to Time Out to complete attendance."}), 400

        time_in_value = current_time_str
        cur.execute(
            "INSERT INTO event_attendance (event_id, usn, date, time_in) VALUES (?, ?, ?, ?)",
            (event_id, barcode, attendance_date, time_in_value)
        )
        conn.commit()
        conn.close()

        if socketio:
            socketio.emit("attendance_update", {
                "event_id": event_id,
                "usn": student["usn"],
                "name": student["name"],
                "course": student["course"],
                "profile_picture": student["profile_picture"],
                "date": today,
                "time_in": time_in_value,
                "time_out": ""
            }, include_self=True)

        return jsonify({
            "record": {
                "usn": student["usn"],
                "name": student["name"],
                "course": student["course"],
                "profile_picture": student["profile_picture"],
                "date": attendance_date,
                "time_in": time_in_value,
                "time_out": ""
            }
        }), 200

    elif action == "time_out":
        if before_time_out_window:
            conn.close()
            if event_date and now.date() < event_date:
                start_label = time_out_start_formatted or "the scheduled time-out window"
                return jsonify({"error": f"Time-out window opens on {event_date.strftime('%B %d, %Y')} at {start_label}."}), 400
            schedule = time_out_start_formatted or "the scheduled time-out window"
            return jsonify({"error": f"Time-out window has not opened yet. Time-out begins at {schedule}."}), 400
        if after_time_out_window:
            conn.close()
            if event_date and now.date() > event_date:
                cutoff_label = time_out_end_formatted or "the scheduled time-out cutoff"
                return jsonify({"error": f"Time-out for this event closed on {event_date.strftime('%B %d, %Y')} at {cutoff_label}."}), 400
            cutoff_label = time_out_end_formatted or "the scheduled time-out cutoff"
            return jsonify({"error": f"Time-out window has ended at {cutoff_label}."}), 400
        if not record:
            time_in_value = "Late"
            time_out_value = current_time_str
            cur.execute(
                "INSERT INTO event_attendance (event_id, usn, date, time_in, time_out) VALUES (?, ?, ?, ?, ?)",
                (event_id, barcode, attendance_date, time_in_value, time_out_value)
            )
            conn.commit()
            conn.close()

            if socketio:
                socketio.emit("attendance_update", {
                    "event_id": event_id,
                    "usn": student["usn"],
                    "name": student["name"],
                    "course": student["course"],
                    "profile_picture": student["profile_picture"],
                    "date": today,
                    "time_in": time_in_value,
                    "time_out": time_out_value
                }, include_self=True)

            return jsonify({
                "record": {
                    "usn": student["usn"],
                    "name": student["name"],
                    "course": student["course"],
                    "profile_picture": student["profile_picture"],
                    "date": attendance_date,
                    "time_in": time_in_value,
                    "time_out": time_out_value
                }
            }), 200

        if record["time_out"]:
            conn.close()
            return jsonify({"error": "Student already timed out for this event."}), 400

        cur.execute(
            "UPDATE event_attendance SET time_out=? WHERE usn=? AND event_id=? AND date=?",
            (current_time_str, barcode, event_id, attendance_date)
        )
        conn.commit()
        conn.close()

        if socketio:
            socketio.emit("attendance_update", {
                "event_id": event_id,
                "usn": student["usn"],
                "name": student["name"],
                "course": student["course"],
                "profile_picture": student["profile_picture"],
                "date": attendance_date,
                "time_in": record["time_in"],
                "time_out": current_time_str
            }, include_self=True)

        return jsonify({
            "record": {
                "usn": student["usn"],
                "name": student["name"],
                "course": student["course"],
                "profile_picture": student["profile_picture"],
                "date": attendance_date,
                "time_in": record["time_in"],
                "time_out": current_time_str
            }
        }), 200

    else:
        conn.close()
        return jsonify({"error": "Invalid action"}), 400

# --------------------------
# Export Attendance to Excel
# --------------------------
@bp.route("/export_excel/<int:event_id>")
@login_required
def export_excel(event_id):
    conn = get_db_connection()
    cur = conn.cursor()
    ensure_event_column("session_slot", cur)
    ensure_event_column("time_out_start", cur)
    ensure_event_column("time_out_end", cur)
    cur.execute(
        "SELECT event_name, event_date, semester, start_time, cutoff_time, session_slot, time_out_start, time_out_end FROM events WHERE id=?",
        (event_id,)
    )
    event_row = cur.fetchone()
    if not event_row:
        conn.close()
        flash("Event not found.", "error")
        return redirect(url_for("event.event"))

    event_name = event_row["event_name"]
    event_date = event_row["event_date"] or ""
    event_semester = event_row["semester"] or ""
    event_session = event_row["session_slot"] or "N/A"
    event_start = event_row["start_time"] or ""
    event_cutoff = event_row["cutoff_time"] or ""
    event_time_out_start = event_row["time_out_start"] or ""
    event_time_out_end = event_row["time_out_end"] or ""

    # Include all students: left join to the first attendance record per student for this event
    cur.execute("""
        SELECT si.usn, si.name, si.course, si.contact, si.address,
               a.date, a.time_in, a.time_out
        FROM student_info si
        LEFT JOIN (
            SELECT usn, MIN(date) AS date,
                   MIN(time_in) AS time_in,
                   MIN(time_out) AS time_out
            FROM event_attendance
            WHERE event_id = ?
            GROUP BY usn
        ) a ON a.usn = si.usn
        ORDER BY si.name
    """, (event_id,))
    rows = cur.fetchall()

    # Pre-compute per-student attendance totals used in the Excel export
    cur.execute("SELECT COUNT(*) AS total_events FROM events")
    total_events_row = cur.fetchone()
    total_events = total_events_row["total_events"] if total_events_row else 0

    cur.execute("""
        SELECT ea.usn, COUNT(DISTINCT ea.event_id) AS attended_count
        FROM event_attendance ea
        INNER JOIN events e ON ea.event_id = e.id
        WHERE ea.time_in IS NOT NULL
          AND ea.time_in != ''
          AND ea.time_in != 'Absent'
          AND ea.time_in != 'Late'
        GROUP BY ea.usn
    """)
    attended_counts = {row["usn"]: row["attended_count"] for row in cur.fetchall()}

    cur.execute("""
        SELECT ea.usn, COUNT(DISTINCT ea.event_id) AS late_count
        FROM event_attendance ea
        INNER JOIN events e ON ea.event_id = e.id
        WHERE ea.time_in = 'Late'
        GROUP BY ea.usn
    """)
    late_counts = {row["usn"]: row["late_count"] for row in cur.fetchall()}

    cur.execute("""
        SELECT ea.usn, COUNT(*) AS no_timeout_count
        FROM event_attendance ea
        INNER JOIN events e ON ea.event_id = e.id
        WHERE ea.time_in IS NOT NULL
          AND ea.time_in != ''
          AND (ea.time_out IS NULL OR ea.time_out = '')
        GROUP BY ea.usn
    """)
    no_timeout_counts = {row["usn"]: row["no_timeout_count"] for row in cur.fetchall()}
    conn.close()

    if not rows:
        flash("⚠ No attendance records to export.", "warning")
        return redirect(url_for("event.event"))

    # Convert to DataFrame with 12-hour time formatting for display
    def _to_12h(val):
        if not val:
            return "Absent"
        if val == "Late":
            return "Late"
        try:
            parts = str(val).split(":")
            h = int(parts[0])
            m = int(parts[1]) if len(parts) > 1 else 0
            ampm = "AM" if h < 12 else "PM"
            h12 = (h % 12) or 12
            return f"{h12}:{m:02d} {ampm}"
        except Exception:
            return val

    def _to_12h_out(val):
        # For Time Out: represent missing values as Absent
        if not val:
            return "Absent"
        try:
            parts = str(val).split(":")
            h = int(parts[0])
            m = int(parts[1]) if len(parts) > 1 else 0
            ampm = "AM" if h < 12 else "PM"
            h12 = (h % 12) or 12
            return f"{h12}:{m:02d} {ampm}"
        except Exception:
            return val

    def _format_event_date(val):
        if not val:
            return "--"
        try:
            return datetime.strptime(val, "%Y-%m-%d").strftime("%B %d, %Y")
        except Exception:
            return val

    def _format_event_time(val):
        if not val:
            return "--"
        try:
            parts = str(val).split(":")
            h = int(parts[0])
            m = int(parts[1]) if len(parts) > 1 else 0
            ampm = "AM" if h < 12 else "PM"
            h12 = (h % 12) or 12
            return f"{h12}:{m:02d} {ampm}"
        except Exception:
            return val

    data = []
    for row in rows:
        usn = row["usn"]
        attended_total = attended_counts.get(usn, 0)
        late_total = late_counts.get(usn, 0)
        no_timeout_total = no_timeout_counts.get(usn, 0)
        missed_total = max(total_events - (attended_total + late_total), 0)
        data.append((
            usn,
            row["name"],
            (row["date"] or event_date),
            _to_12h(row["time_in"]),
            _to_12h_out(row["time_out"]),
            attended_total,
            missed_total,
            late_total,
            no_timeout_total
        ))

    df = pd.DataFrame(
        data,
        columns=[
            "USN",
            "Name",
            "Date",
            "Time In",
            "Time Out",
            "Attended",
            "Missed",
            "Late",
            "No Timeout"
        ]
    )

    time_in_col_idx = df.columns.get_loc("Time In")
    time_out_col_idx = df.columns.get_loc("Time Out")

    total_students = len(rows)
    time_in_on_time = 0
    time_in_late = 0
    time_out_completed = 0
    time_out_pending = 0
    for row in rows:
        time_in_raw = (row["time_in"] or "").strip()
        time_out_raw = (row["time_out"] or "").strip()
        if time_in_raw:
            if time_in_raw == "Late":
                time_in_late += 1
            else:
                time_in_on_time += 1
            if time_out_raw:
                time_out_completed += 1
            else:
                time_out_pending += 1
    total_present = time_in_on_time + time_in_late
    total_absent = max(total_students - total_present, 0)

    meta_rows = [
        ("Event ID", event_id),
        ("Event Name", event_name or ""),
        ("Event Date", _format_event_date(event_date)),
        ("Session", event_session),
        ("Semester", event_semester),
        ("Time-In Opens", _format_event_time(event_start)),
        ("Time-In Closes", _format_event_time(event_cutoff)),
        ("Time-Out Opens", _format_event_time(event_time_out_start)),
        ("Time-Out Closes", _format_event_time(event_time_out_end)),
        ("", ""),
        ("Total Registered Students", total_students),
        ("Timed In (On Time)", time_in_on_time),
        ("Timed In (Late)", time_in_late),
        ("Completed Time-Out", time_out_completed),
        ("Pending Time-Out", time_out_pending),
        ("Absent", total_absent),
        ("Exported On", datetime.now().strftime("%B %d, %Y %I:%M %p"))
    ]

    # Save to in-memory Excel with formatting
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        table_start_row = len(meta_rows) + 3
        df.to_excel(writer, index=False, sheet_name="Attendance", startrow=table_start_row)
        workbook = writer.book
        worksheet = writer.sheets["Attendance"]

        # Title and metadata
        title_format = workbook.add_format({'bold': True, 'font_size': 14})
        label_format = workbook.add_format({'bold': True})
        value_format = workbook.add_format({})

        last_col = max(len(df.columns) - 1, 0)
        worksheet.merge_range(0, 0, 0, last_col, event_name or "Attendance Report", title_format)

        meta_start_row = 2
        for idx, (label, value) in enumerate(meta_rows):
            worksheet.write(meta_start_row + idx, 0, label, label_format)
            worksheet.write(meta_start_row + idx, 1, value, value_format)

        # Header formatting
        header_format = workbook.add_format({
            'bold': True,
            'bg_color': '#2E2E2E',
            'font_color': 'white',
            'border': 1
        })
        for col_num, value in enumerate(df.columns.values):
            worksheet.write(table_start_row, col_num, value, header_format)
            worksheet.set_column(col_num, col_num, 20)
        worksheet.set_column(0, 1, 25)

        # Define color formats
        green_format = workbook.add_format({
            'bg_color': '#00FF00',  # Green background
            'font_color': 'black'
        })
        red_format = workbook.add_format({
            'bg_color': '#FF0000',   # Red background
            'font_color': 'white'
        })
        orange_format = workbook.add_format({
            'bg_color': '#FFA500',   # Orange background for late
            'font_color': 'black'
        })
        attended_format = workbook.add_format({
            'bg_color': '#DCFCE7',
            'font_color': '#166534'
        })
        missed_format = workbook.add_format({
            'bg_color': '#FEE2E2',
            'font_color': '#991B1B'
        })
        late_format = workbook.add_format({
            'bg_color': '#FEF3C7',
            'font_color': '#92400E'
        })
        no_timeout_format = workbook.add_format({
            'bg_color': '#EDE9FE',
            'font_color': '#6B21A8'
        })

        attended_col_idx = df.columns.get_loc("Attended")
        missed_col_idx = df.columns.get_loc("Missed")
        late_col_idx = df.columns.get_loc("Late")
        no_timeout_col_idx = df.columns.get_loc("No Timeout")

        # Apply color coding based on attendance status
        data_start_row = table_start_row + 1
        for row_num in range(len(df)):
            time_in_value = df.iloc[row_num]['Time In']
            time_out_value = df.iloc[row_num]['Time Out']
            excel_row = data_start_row + row_num
            
            # Case 1: Student is present (has both time-in and time-out)
            if time_in_value != 'Absent' and time_out_value != 'Absent':
                if time_in_value == 'Late':
                    # Late arrival - orange for time-in, green for time-out
                    worksheet.write(excel_row, time_in_col_idx, time_in_value, orange_format)
                    worksheet.write(excel_row, time_out_col_idx, time_out_value, green_format)
                else:
                    # On time - green for both
                    worksheet.write(excel_row, time_in_col_idx, time_in_value, green_format)
                    worksheet.write(excel_row, time_out_col_idx, time_out_value, green_format)
            
            # Case 2: Student has time-in but no time-out
            elif time_in_value != 'Absent' and time_out_value == 'Absent':
                if time_in_value == 'Late':
                    # Late arrival but didn't time out - orange for time-in, red for time-out
                    worksheet.write(excel_row, time_in_col_idx, time_in_value, orange_format)
                    worksheet.write(excel_row, time_out_col_idx, time_out_value, red_format)
                else:
                    # On time but didn't time out - green for time-in, red for time-out
                    worksheet.write(excel_row, time_in_col_idx, time_in_value, green_format)
                    worksheet.write(excel_row, time_out_col_idx, time_out_value, red_format)
            
            # Case 3: Student is completely absent (no time-in, no time-out)
            else:
                # Red for both columns
                worksheet.write(excel_row, time_in_col_idx, time_in_value, red_format)
                worksheet.write(excel_row, time_out_col_idx, time_out_value, red_format)

            # Apply overview-inspired color coding to totals
            worksheet.write(excel_row, attended_col_idx, df.iloc[row_num]['Attended'], attended_format)
            worksheet.write(excel_row, missed_col_idx, df.iloc[row_num]['Missed'], missed_format)
            worksheet.write(excel_row, late_col_idx, df.iloc[row_num]['Late'], late_format)
            worksheet.write(excel_row, no_timeout_col_idx, df.iloc[row_num]['No Timeout'], no_timeout_format)

    output.seek(0)
    safe_event_name = ''.join(ch if ch.isalnum() or ch in (' ', '-', '_') else '_' for ch in (event_name or "event"))
    safe_event_name = '_'.join(safe_event_name.split()) or f"event_{event_id}"
    date_part = event_date.replace('-', '') if event_date else datetime.now().strftime('%Y%m%d')
    filename = f"{safe_event_name}_{date_part}_attendance.xlsx"
    return send_file(output, download_name=filename, as_attachment=True)

# --------------------------
# Manual Attendance Entry (override)
# --------------------------
@bp.route("/manual_attendance", methods=["POST"])
@login_required
def manual_attendance():
    data = request.get_json() or {}
    required = ["event_id", "usn", "name", "date"]
    if not all(data.get(k) for k in required):
        return jsonify({"error": "Missing required fields."}), 400

    event_id = data["event_id"]
    usn = data["usn"].strip()
    name = data["name"].strip()
    date = data["date"].strip()
    time_in = (data.get("time_in") or "").strip()
    time_out = (data.get("time_out") or "").strip()

    conn = get_db_connection()
    cur = conn.cursor()

    # Ensure event exists and fetch details
    cur.execute("SELECT id, event_date FROM events WHERE id=?", (event_id,))
    event_row = cur.fetchone()
    if not event_row:
        conn.close()
        return jsonify({"error": "Event not found."}), 404
    event_date_db = (event_row["event_date"] or "").strip()

    if event_date_db and date != event_date_db:
        conn.close()
        return jsonify({"error": "Manual attendance date must match the scheduled event date."}), 400

    if event_date_db:
        try:
            event_day = datetime.strptime(event_date_db, "%Y-%m-%d").date()
        except ValueError:
            event_day = None
        if event_day and datetime.now().date() < event_day:
            conn.close()
            return jsonify({"error": "Manual attendance is only allowed on or after the event date."}), 400

    # Ensure student exists and name matches
    cur.execute("SELECT name FROM student_info WHERE usn=?", (usn,))
    row_check = cur.fetchone()
    if not row_check:
        conn.close()
        return jsonify({"error": "Student not found in student list. Please add the student first."}), 400
    db_name = row_check["name"]
    if (db_name or "").strip().lower() != name.strip().lower():
        conn.close()
        return jsonify({"error": f"USN and Name do not match. Expected name for USN {usn} is '{db_name}'."}), 400

    # Upsert attendance for that date
    cur.execute("SELECT id FROM event_attendance WHERE event_id=? AND usn=? AND date=?", (event_id, usn, date))
    row = cur.fetchone()
    if row:
        cur.execute(
            "UPDATE event_attendance SET time_in=?, time_out=? WHERE id=?",
            (time_in, time_out, row["id"])
        )
    else:
        cur.execute(
            "INSERT INTO event_attendance (event_id, usn, date, time_in, time_out) VALUES (?, ?, ?, ?, ?)",
            (event_id, usn, date, time_in, time_out)
        )
    conn.commit()

    # Return record for UI update
    cur.execute(
        "SELECT ea.usn, si.name, ea.date, ea.time_in, ea.time_out FROM event_attendance ea JOIN student_info si ON si.usn=ea.usn WHERE ea.event_id=? AND ea.usn=? AND ea.date=?",
        (event_id, usn, date)
    )
    rec = cur.fetchone()
    conn.close()

    return jsonify({
        "record": {
            "event_id": event_id,
            "usn": rec["usn"],
            "name": rec["name"],
            "date": rec["date"],
            "time_in": rec["time_in"] or "",
            "time_out": rec["time_out"] or ""
        }
    }), 200

# --------------------------
# Update Existing Attendance Record
# --------------------------
@bp.route("/update_attendance", methods=["POST"])
@login_required
def update_attendance():
    """Update time_in and time_out for an existing attendance record"""
    data = request.get_json() or {}
    
    event_id = data.get("event_id")
    usn = data.get("usn", "").strip()
    date = data.get("date", "").strip()
    time_in = data.get("time_in", "").strip()
    time_out = data.get("time_out", "").strip()
    
    if not all([event_id, usn, date]):
        return jsonify({"error": "Missing required fields (event_id, usn, date)."}), 400
    
    conn = get_db_connection()
    cur = conn.cursor()
    
    # Check if attendance record exists
    cur.execute(
        "SELECT id FROM event_attendance WHERE event_id=? AND usn=? AND date=?",
        (event_id, usn, date)
    )
    record = cur.fetchone()
    
    if not record:
        conn.close()
        return jsonify({"error": "Attendance record not found."}), 404
    
    # Update the record
    cur.execute(
        "UPDATE event_attendance SET time_in=?, time_out=? WHERE id=?",
        (time_in, time_out, record["id"])
    )
    conn.commit()
    
    # Fetch updated record with student name
    cur.execute("""
        SELECT ea.usn, si.name, ea.date, ea.time_in, ea.time_out
        FROM event_attendance ea
        JOIN student_info si ON si.usn = ea.usn
        WHERE ea.id=?
    """, (record["id"],))
    
    updated = cur.fetchone()
    conn.close()
    
    # Emit real-time update
    if socketio:
        socketio.emit("attendance_update", {
            "event_id": event_id,
            "usn": updated["usn"],
            "name": updated["name"],
            "date": updated["date"],
            "time_in": updated["time_in"] or "",
            "time_out": updated["time_out"] or ""
        })
    
    return jsonify({
        "success": True,
        "record": {
            "event_id": event_id,
            "usn": updated["usn"],
            "name": updated["name"],
            "date": updated["date"],
            "time_in": updated["time_in"] or "",
            "time_out": updated["time_out"] or ""
        }
    }), 200


# --------------------------
# Get Real-time Event Stats
# --------------------------
@bp.route("/event_stats/<int:event_id>")
@login_required
def get_event_stats(event_id):
    """Get real-time attendance statistics for a specific event"""
    conn = get_db_connection()
    cur = conn.cursor()
    
    # Get event info
    cur.execute("SELECT event_name FROM events WHERE id = ?", (event_id,))
    event_row = cur.fetchone()
    if not event_row:
        conn.close()
        return jsonify({"success": False, "message": "Event not found"}), 404
    
    event_name = event_row["event_name"]
    
    # Calculate real-time attendance stats
    cur.execute("""
        SELECT
            COUNT(CASE WHEN time_in IS NOT NULL AND time_in != '' AND time_in != 'Late' 
                       AND time_out IS NOT NULL AND time_out != '' THEN 1 END) AS attended,
            COUNT(CASE WHEN time_in = 'Late' THEN 1 END) AS late,
            COUNT(CASE WHEN time_in IS NOT NULL AND time_in != '' AND time_in != 'Late' 
                       AND (time_out IS NULL OR time_out = '') THEN 1 END) AS no_time_out,
            COUNT(*) AS total_present
        FROM event_attendance
        WHERE event_id = ?
    """, (event_id,))
    
    stats_row = cur.fetchone()
    
    # Get total student count
    cur.execute("SELECT COUNT(*) as total_students FROM student_info")
    total_students = cur.fetchone()["total_students"]
    
    conn.close()
    
    if stats_row:
        attended = stats_row["attended"] or 0
        late = stats_row["late"] or 0
        no_time_out = stats_row["no_time_out"] or 0
        total_present = stats_row["total_present"] or 0
        absent = max(0, total_students - total_present)
    else:
        attended = late = no_time_out = 0
        absent = total_students
    
    stats = {
        "attended": attended,
        "late": late,
        "no_time_out": no_time_out,
        "absent": absent,
        "total_students": total_students,
        "total_present": total_present
    }
    
    return jsonify({
        "success": True,
        "event_name": event_name,
        "stats": stats
    })
