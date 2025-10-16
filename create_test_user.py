import sqlite3
from werkzeug.security import generate_password_hash

# Connect to database
conn = sqlite3.connect("osas_attendance.db")
cursor = conn.cursor()

# Create test admin user
username = "admin"
password = "admin123"
user_type = "admin"

# Hash the password
hashed_password = generate_password_hash(password)

try:
    # Insert test user
    cursor.execute("""
        INSERT INTO user_accounts (username, password, user_type)
        VALUES (?, ?, ?)
    """, (username, hashed_password, user_type))
    
    conn.commit()
    print(f"✅ Test user created successfully!")
    print(f"Username: {username}")
    print(f"Password: {password}")
    print(f"User Type: {user_type}")
    
except sqlite3.IntegrityError:
    print("⚠️ User already exists")
except Exception as e:
    print(f"❌ Error: {e}")

finally:
    conn.close()