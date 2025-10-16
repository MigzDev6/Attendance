import sqlite3
import time
import functools
from typing import Callable, Any

DB_PATH = "osas_attendance.db"

def get_db_connection():
    """Get a database connection with optimized settings for concurrency"""
    conn = sqlite3.connect(DB_PATH, timeout=30)  # 30 second timeout
    conn.row_factory = sqlite3.Row
    
    # Enable WAL mode for better concurrency
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")  # 30 second busy timeout
    conn.execute("PRAGMA synchronous=NORMAL")  # Better performance
    conn.execute("PRAGMA cache_size=10000")   # Larger cache
    conn.execute("PRAGMA temp_store=memory")  # Store temp data in memory
    
    return conn

def with_db_retry(max_retries: int = 3, delay: float = 0.1):
    """Decorator to retry database operations on busy/lock errors"""
    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs) -> Any:
            last_exception = None
            
            for attempt in range(max_retries):
                try:
                    return func(*args, **kwargs)
                except sqlite3.OperationalError as e:
                    last_exception = e
                    if "database is locked" in str(e).lower() or "busy" in str(e).lower():
                        if attempt < max_retries - 1:  # Don't sleep on last attempt
                            time.sleep(delay * (2 ** attempt))  # Exponential backoff
                            continue
                    raise  # Re-raise if not a lock/busy error
                except Exception as e:
                    # For other exceptions, don't retry
                    raise
            
            # If all retries failed, raise the last exception
            raise last_exception
            
        return wrapper
    return decorator

def execute_with_retry(query: str, params: tuple = (), fetch_one: bool = False, fetch_all: bool = False):
    """Execute a database query with automatic retry on lock/busy errors"""
    @with_db_retry(max_retries=5, delay=0.1)
    def _execute():
        conn = get_db_connection()
        try:
            cur = conn.cursor()
            cur.execute(query, params)
            
            if fetch_one:
                result = cur.fetchone()
            elif fetch_all:
                result = cur.fetchall()
            else:
                result = cur.rowcount
                
            conn.commit()
            return result
        finally:
            conn.close()
    
    return _execute()

def init_database():
    """Initialize database with WAL mode and create tables if needed"""
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        
        # Create student_info table if it doesn't exist
        cur.execute('''
            CREATE TABLE IF NOT EXISTS student_info (
                usn TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                course TEXT NOT NULL,
                contact TEXT NOT NULL,
                address TEXT,
                profile_picture TEXT
            )
        ''')
        
        # Create events table if it doesn't exist
        cur.execute('''
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_name TEXT NOT NULL,
                event_date TEXT NOT NULL,
                semester TEXT NOT NULL,
                start_time TEXT,
                cutoff_time TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # Create attendance table if it doesn't exist
        cur.execute('''
            CREATE TABLE IF NOT EXISTS attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id INTEGER NOT NULL,
                usn TEXT NOT NULL,
                time_in TEXT,
                time_out TEXT,
                status TEXT DEFAULT 'Present',
                FOREIGN KEY (event_id) REFERENCES events (id),
                FOREIGN KEY (usn) REFERENCES student_info (usn)
            )
        ''')
        
        # Create users table if it doesn't exist
        cur.execute('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                user_type TEXT NOT NULL DEFAULT 'officer',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        conn.commit()
        conn.close()
        print("[SUCCESS] Database initialized successfully with WAL mode")
        
    except Exception as e:
        print(f"[ERROR] Error initializing database: {e}")