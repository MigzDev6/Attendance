import sqlite3

# Add address column to student_info table
def add_address_column():
    try:
        conn = sqlite3.connect('osas_attendance.db')
        cursor = conn.cursor()
        
        # Check if address column already exists
        cursor.execute("PRAGMA table_info(student_info)")
        columns = [column[1] for column in cursor.fetchall()]
        
        if 'address' not in columns:
            # Add address column
            cursor.execute("ALTER TABLE student_info ADD COLUMN address TEXT DEFAULT ''")
            conn.commit()
            print("✅ Address column added successfully to student_info table")
        else:
            print("ℹ️ Address column already exists in student_info table")
        
        # Verify the schema
        cursor.execute("PRAGMA table_info(student_info)")
        print("\nUpdated table schema:")
        for row in cursor.fetchall():
            print(f"  {row[1]} ({row[2]})")
            
    except Exception as e:
        print(f"❌ Error: {e}")
    finally:
        conn.close()

if __name__ == "__main__":
    add_address_column()