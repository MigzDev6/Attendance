import sqlite3

# ==================================================
# Add profile_picture column to student_info table
# ==================================================

conn = sqlite3.connect("osas_attendance.db")
cursor = conn.cursor()

try:
    # Check if column already exists
    cursor.execute("PRAGMA table_info(student_info)")
    columns = [row[1] for row in cursor.fetchall()]
    
    if 'profile_picture' not in columns:
        # Add profile_picture column
        cursor.execute("""
            ALTER TABLE student_info 
            ADD COLUMN profile_picture TEXT DEFAULT NULL
        """)
        conn.commit()
        print("✅ Successfully added 'profile_picture' column to student_info table!")
    else:
        print("ℹ️ Column 'profile_picture' already exists in student_info table.")
        
except Exception as e:
    print(f"❌ Error: {e}")
    conn.rollback()
finally:
    conn.close()
