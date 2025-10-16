import sqlite3
import os
import time
from werkzeug.utils import secure_filename
from flask import Blueprint, render_template, request, jsonify, redirect, url_for, flash, session
from app.database import get_db_connection, with_db_retry

bp = Blueprint("stud_profiling", __name__, template_folder="../templates")

DB_PATH = "osas_attendance.db"
UPLOAD_FOLDER = os.path.join("static", "uploads", "profile_pictures")
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif'}

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

# Database connection function imported from app.database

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

# -------------------------
# STUDENT LIST
# -------------------------
@bp.route("/stud_list")
@login_required
def stud_list():
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT usn, name, course, contact, profile_picture, address FROM student_info")
    students = cur.fetchall()
    conn.close()
    students_list = [dict(row) for row in students]
    return render_template("stud_list.html", students=students_list, user_name=session.get("username", "Officer"))

# -------------------------
# STUDENT PROFILE
# -------------------------
@bp.route("/stud_profiling")
@login_required
def stud_profiling():
    usn = request.args.get("usn")
    if not usn:
        return "Student not found", 404

    conn = get_db_connection()
    cur = conn.cursor()

    # Fetch student info
    cur.execute("SELECT * FROM student_info WHERE usn=?", (usn,))
    student = cur.fetchone()
    if not student:
        conn.close()
        return "Student not found", 404
    student = dict(student)

    # Fetch all valid events
    cur.execute("SELECT id, event_name, event_date FROM events ORDER BY event_date DESC")
    events_all = [dict(row) for row in cur.fetchall()]
    total_events = len(events_all)

    # Count attended events
    cur.execute("""
        SELECT COUNT(DISTINCT ea.event_id) as attended_count
        FROM event_attendance ea
        INNER JOIN events e ON ea.event_id = e.id
        WHERE ea.usn=?
          AND ea.time_in IS NOT NULL
          AND ea.time_in != ''
          AND ea.time_in != 'Absent'
          AND ea.time_in != 'Late'
    """, (usn,))
    attended_count = cur.fetchone()["attended_count"]

    # Count late events
    cur.execute("""
        SELECT COUNT(DISTINCT ea.event_id) as late_count
        FROM event_attendance ea
        INNER JOIN events e ON ea.event_id = e.id
        WHERE ea.usn=?
          AND ea.time_in = 'Late'
    """, (usn,))
    late_count = cur.fetchone()["late_count"]

   # Count no timeout (only for existing events)
    cur.execute("""
        SELECT COUNT(*) as no_timeout_count
        FROM event_attendance ea
        JOIN events e ON ea.event_id = e.id
        WHERE ea.usn = ?
        AND (ea.time_in IS NOT NULL AND ea.time_in != '')  -- must have time_in
        AND (ea.time_out IS NULL OR ea.time_out = '')      -- missing time_out
    """, (usn,))

    no_timeout_count = cur.fetchone()["no_timeout_count"]

    # Missed events
    missed_count = total_events - (attended_count + late_count)

    # Build event history with proper status including no timeout
    cur.execute("""
        SELECT e.id, e.event_name, e.event_date,
               ea.time_in, ea.time_out,
               CASE
                   WHEN ea.time_in IS NULL OR ea.time_in = '' OR ea.time_in = 'Absent' THEN 'Missed'
                   WHEN ea.time_in = 'Late' THEN 'Late'
                   ELSE 'Attended'
               END as status
        FROM events e
        LEFT JOIN event_attendance ea
        ON e.id = ea.event_id AND ea.usn=?
        ORDER BY e.event_date DESC
    """, (usn,))
    event_history = [dict(row) for row in cur.fetchall()]

    conn.close()
    return render_template(
        "stud_profiling.html",
        student=student,
        attended=attended_count,
        missed=missed_count,
        late=late_count,
        no_timeout=no_timeout_count,
        events=event_history,
        user_name=session.get("username", "Officer")
    )

# -------------------------
# ADD STUDENT
# -------------------------
@bp.route("/add_student", methods=["POST"])
@login_required
def add_student():
    data = request.get_json()
    usn = data.get("usn")
    name = data.get("name")
    course = data.get("course")
    contact = data.get("contact")
    address = data.get("address", "")

    if not all([usn, name, course, contact]):
        return jsonify({"success": False, "message": "All fields are required.", "category":"error"})

    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Enable WAL mode to reduce database locking issues
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=30000")  # 30 second timeout
        
        # Check if USN already exists and handle gracefully
        cur.execute("SELECT usn FROM student_info WHERE usn=?", (usn,))
        if cur.fetchone():
            # USN exists, but allow adding with a modified USN
            import time
            original_usn = usn
            new_usn = f"{usn}_dup_{int(time.time())}"
            cur.execute("INSERT INTO student_info (usn, name, course, contact, address) VALUES (?,?,?,?,?)",
                        (new_usn, name, course, contact, address))
            conn.commit()
            conn.close()
            return jsonify({
                "success": True, 
                "message": f"Student {name} added successfully! USN was changed from {original_usn} to {new_usn} due to duplicate.", 
                "category": "success",
                "new_usn": new_usn,
                "usn_changed": True
            })
        else:
            # Normal insertion
            cur.execute("INSERT INTO student_info (usn, name, course, contact, address) VALUES (?,?,?,?,?)",
                        (usn, name, course, contact, address))
            conn.commit()
            conn.close()
            return jsonify({"success": True, "message": f"Student {name} added successfully!", "category":"success"})
            
    except sqlite3.OperationalError as e:
        if "database is locked" in str(e).lower():
            return jsonify({"success": False, "message": "Database is temporarily busy. Please try again in a moment.", "category":"error"})
        else:
            return jsonify({"success": False, "message": f"Database error: {str(e)}", "category":"error"})
    except sqlite3.IntegrityError as e:
        return jsonify({"success": False, "message": f"Data integrity error: {str(e)}", "category":"error"})
    except Exception as e:
        return jsonify({"success": False, "message": f"Unexpected error: {str(e)}", "category":"error"})

# -------------------------
# UPDATE STUDENT
# -------------------------
@bp.route("/update_student/<string:usn>", methods=["POST"])
@login_required
def update_student(usn):
    data = request.get_json()
    name = data.get("name")
    new_usn = data.get("usn")
    course = data.get("course")
    contact = data.get("contact")
    address = data.get("address", "")

    if not all([name, new_usn, course, contact]):
        return jsonify({"success": False, "message": "All fields are required.", "category":"error"})

    # Retry mechanism for database operations
    max_retries = 3
    last_error = None
    
    for attempt in range(max_retries):
        try:
            conn = get_db_connection()
            cur = conn.cursor()
            
            # Check if the student exists with the old USN
            cur.execute("SELECT * FROM student_info WHERE usn=?", (usn,))
            student = cur.fetchone()
            if not student:
                conn.close()
                return jsonify({"success": False, "message": "Student not found.", "category":"error"})
            
            # If USN is changing, handle potential conflicts differently
            if new_usn != usn:
                cur.execute("SELECT usn FROM student_info WHERE usn=?", (new_usn,))
                existing_student = cur.fetchone()
                
                if existing_student:
                    # Allow the change but with a warning - we'll handle duplicates by making USN unique later
                    # For now, we'll create a temporary unique USN and then update
                    import time
                    temp_usn = f"temp_{int(time.time())}_{new_usn}"
                    
                    # First update to temporary USN
                    cur.execute("UPDATE student_info SET usn=? WHERE usn=?", (temp_usn, usn))
                    cur.execute("UPDATE attendance SET usn=? WHERE usn=?", (temp_usn, usn))
                    
                    # Then update the existing student with the old USN to a backup
                    backup_usn = f"backup_{int(time.time())}_{new_usn}"
                    cur.execute("UPDATE student_info SET usn=? WHERE usn=?", (backup_usn, new_usn))
                    cur.execute("UPDATE attendance SET usn=? WHERE usn=?", (backup_usn, new_usn))
                    
                    # Finally set our student to the desired USN
                    cur.execute("UPDATE student_info SET usn=?, name=?, course=?, contact=?, address=? WHERE usn=?",
                                (new_usn, name, course, contact, address, temp_usn))
                    cur.execute("UPDATE attendance SET usn=? WHERE usn=?", (new_usn, temp_usn))
                    
                    conn.commit()
                    conn.close()
                    
                    return jsonify({
                        "success": True, 
                        "message": f"Student {name} updated successfully! Previous student with USN {new_usn} was moved to {backup_usn}.", 
                        "category": "success",
                        "new_usn": new_usn,
                        "usn_changed": True,
                        "had_conflict": True
                    })
                else:
                    # Normal USN change - no conflict
                    cur.execute("UPDATE student_info SET usn=?, name=?, course=?, contact=?, address=? WHERE usn=?",
                                (new_usn, name, course, contact, address, usn))
                    cur.execute("UPDATE attendance SET usn=? WHERE usn=?", (new_usn, usn))
            else:
                # USN is not changing, just update other fields
                cur.execute("UPDATE student_info SET name=?, course=?, contact=?, address=? WHERE usn=?",
                            (name, course, contact, address, usn))
            
            # Commit the transaction
            conn.commit()
            
            # Verify the student record exists after update
            cur.execute("SELECT * FROM student_info WHERE usn=?", (new_usn,))
            updated_student = cur.fetchone()
            
            conn.close()
            
            if not updated_student:
                return jsonify({"success": False, "message": "Failed to update student record.", "category":"error"})
            
            # Return success with the new USN for frontend to handle URL changes
            return jsonify({
                "success": True, 
                "message": f"Student {name} updated successfully!", 
                "category": "success",
                "new_usn": new_usn,
                "usn_changed": new_usn != usn
            })
            
        except sqlite3.OperationalError as e:
            last_error = e
            if "database is locked" in str(e).lower() or "busy" in str(e).lower():
                if attempt < max_retries - 1:  # Not the last attempt
                    time.sleep(0.1 * (2 ** attempt))  # Exponential backoff
                    continue
            # If not a lock error or last attempt, fall through to error handling
            break
        except sqlite3.IntegrityError as e:
            last_error = e
            break  # Don't retry integrity errors
        except Exception as e:
            last_error = e
            break  # Don't retry other exceptions
    
    # Handle final error after all retries
    if isinstance(last_error, sqlite3.OperationalError):
        if "database is locked" in str(last_error).lower():
            return jsonify({"success": False, "message": "Database is temporarily busy. Please try again in a moment.", "category":"error"})
        else:
            return jsonify({"success": False, "message": f"Database error: {str(last_error)}", "category":"error"})
    elif isinstance(last_error, sqlite3.IntegrityError):
        return jsonify({"success": False, "message": f"Data integrity error: {str(last_error)}", "category":"error"})
    else:
        return jsonify({"success": False, "message": f"Unexpected error: {str(last_error)}", "category":"error"})# -------------------------
# DELETE STUDENT
# -------------------------
@bp.route("/delete_student/<string:usn>", methods=["POST"])
@login_required
def delete_student(usn):
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Get profile picture path before deleting
        cur.execute("SELECT profile_picture FROM student_info WHERE usn=?", (usn,))
        student = cur.fetchone()
        
        if student and student["profile_picture"]:
            # Delete the profile picture file
            pic_path = os.path.join(UPLOAD_FOLDER, student["profile_picture"])
            if os.path.exists(pic_path):
                os.remove(pic_path)
        
        cur.execute("DELETE FROM student_info WHERE usn=?", (usn,))
        if cur.rowcount == 0:
            conn.close()
            return jsonify({"success": False, "message": "Student not found.", "category":"error"})
        conn.commit()
        conn.close()
        return jsonify({"success": True, "message": f"Student {usn} deleted successfully!", "category":"success"})
    except sqlite3.OperationalError as e:
        if "database is locked" in str(e).lower():
            return jsonify({"success": False, "message": "Database is temporarily busy. Please try again in a moment.", "category":"error"})
        else:
            return jsonify({"success": False, "message": f"Database error: {str(e)}", "category":"error"})
    except Exception as e:
        return jsonify({"success": False, "message": f"Unexpected error: {str(e)}", "category":"error"})

# -------------------------
# UPLOAD PROFILE PICTURE
# -------------------------
@bp.route("/upload_profile_picture/<string:usn>", methods=["POST"])
@login_required
def upload_profile_picture(usn):
    try:
        # Check if file is in request
        if 'profile_picture' not in request.files:
            return jsonify({"success": False, "message": "No file uploaded.", "category": "error"})
        
        file = request.files['profile_picture']
        
        # Check if file is selected
        if file.filename == '':
            return jsonify({"success": False, "message": "No file selected.", "category": "error"})
        
        # Validate file type
        if not allowed_file(file.filename):
            return jsonify({"success": False, "message": "Invalid file type. Only PNG, JPG, JPEG, and GIF allowed.", "category": "error"})
        
        # Connect to database
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Check if student exists
        cur.execute("SELECT profile_picture FROM student_info WHERE usn=?", (usn,))
        student = cur.fetchone()
        
        if not student:
            conn.close()
            return jsonify({"success": False, "message": "Student not found.", "category": "error"})
        
        # Delete old profile picture if exists
        if student["profile_picture"]:
            old_pic_path = os.path.join(UPLOAD_FOLDER, student["profile_picture"])
            if os.path.exists(old_pic_path):
                os.remove(old_pic_path)
        
        # Save new file with secure filename
        filename = secure_filename(f"{usn}_{file.filename}")
        filepath = os.path.join(UPLOAD_FOLDER, filename)
        file.save(filepath)
        
        # Update database with new filename
        cur.execute("UPDATE student_info SET profile_picture=? WHERE usn=?", (filename, usn))
        conn.commit()
        conn.close()
        
        return jsonify({
            "success": True, 
            "message": "Profile picture uploaded successfully!", 
            "category": "success",
            "filename": filename
        })
    
    except Exception as e:
        return jsonify({"success": False, "message": str(e), "category": "error"})
