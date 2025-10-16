import sqlite3
from datetime import datetime
from config import Config

class Database:
    def __init__(self, db_path=None):
        self.db_path = db_path or Config.DATABASE_PATH
    
    def get_connection(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn
    
    def execute_query(self, query, params=None):
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            if params:
                cursor.execute(query, params)
            else:
                cursor.execute(query)
            conn.commit()
            return cursor.fetchall()
        finally:
            conn.close()
    
    def execute_insert(self, query, params):
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(query, params)
            conn.commit()
            return cursor.lastrowid
        finally:
            conn.close()

class Student:
    def __init__(self, usn, name, course, contact, address=None, profile_picture=None):
        self.usn = usn
        self.name = name
        self.course = course
        self.contact = contact
        self.address = address
        self.profile_picture = profile_picture
    
    def to_dict(self):
        return {
            'usn': self.usn,
            'name': self.name,
            'course': self.course,
            'contact': self.contact,
            'address': self.address,
            'profile_picture': self.profile_picture
        }

class Event:
    def __init__(self, event_name, event_date, semester, start_time=None, cutoff_time=None, session_slot=None):
        self.event_name = event_name
        self.event_date = event_date
        self.semester = semester
        self.start_time = start_time
        self.cutoff_time = cutoff_time
        self.session_slot = session_slot
    
    def to_dict(self):
        return {
            'event_name': self.event_name,
            'event_date': self.event_date,
            'semester': self.semester,
            'start_time': self.start_time,
            'cutoff_time': self.cutoff_time,
            'session_slot': self.session_slot
        }

class AttendanceRecord:
    def __init__(self, event_id, usn, date, time_in=None, time_out=None):
        self.event_id = event_id
        self.usn = usn
        self.date = date
        self.time_in = time_in
        self.time_out = time_out
    
    def to_dict(self):
        return {
            'event_id': self.event_id,
            'usn': self.usn,
            'date': self.date,
            'time_in': self.time_in,
            'time_out': self.time_out
        }
