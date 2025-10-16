import os

class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY') or 'supersecret_attendance_system_2024'
    DATABASE_PATH = os.path.join(os.getcwd(), 'osas_attendance.db')
    UPLOAD_FOLDER = os.path.join('static', 'uploads', 'profile_pictures')
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024
    ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif'}
    
class DevelopmentConfig(Config):
    DEBUG = True
    
class ProductionConfig(Config):
    DEBUG = False

config = {
    'development': DevelopmentConfig,
    'production': ProductionConfig,
    'default': DevelopmentConfig
}
