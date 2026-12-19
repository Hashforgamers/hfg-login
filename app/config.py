# app/config.py

import os

class Config:
    APP_ENV = os.getenv("APP_ENV", os.getenv("FLASK_ENV", "development")).lower()
    SECRET_KEY = os.getenv('SECRET_KEY', 'dev-secret-change-me')
    JWT_SECRET_KEY = os.getenv('JWT_SECRET_KEY', 'dev-jwt-secret-change-me')

    SQLALCHEMY_DATABASE_URI = os.getenv(
        'DATABASE_URI',
        'postgresql://postgres:postgres@db:5432/vendor_db'
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Add safe engine options for Neon / Postgres
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,
        "pool_recycle": int(os.getenv("DB_POOL_RECYCLE_SEC", "1800")),
        "pool_size": int(os.getenv("DB_POOL_SIZE", "10")),
        "max_overflow": int(os.getenv("DB_MAX_OVERFLOW", "20")),
        "pool_timeout": int(os.getenv("DB_POOL_TIMEOUT_SEC", "30")),
    }
    SQLALCHEMY_ECHO = os.getenv("SQLALCHEMY_ECHO", "false").lower() == "true"

    # Redis Configuration
    REDIS_URL = os.getenv("REDIS_URL")
    REDIS_HOST = os.getenv('REDIS_HOST', 'localhost')
    REDIS_PORT = int(os.getenv('REDIS_PORT', 6379))
    REDIS_DB = int(os.getenv('REDIS_DB', 0))
    
    MAIL_SERVER         = os.getenv('MAIL_SERVER', 'mail.smtp2go.com')
    MAIL_PORT           = int(os.getenv('MAIL_PORT', 2525))
    MAIL_USE_TLS        = os.getenv('MAIL_USE_TLS', 'true').lower() == 'true'
    MAIL_USE_SSL        = os.getenv('MAIL_USE_SSL', 'false').lower() == 'true'
    MAIL_USERNAME       = os.getenv('MAIL_USERNAME')
    MAIL_PASSWORD       = os.getenv('MAIL_PASSWORD')
    MAIL_DEFAULT_SENDER = os.getenv('MAIL_DEFAULT_SENDER')

    CORS_ALLOWED_ORIGINS = os.getenv("CORS_ALLOWED_ORIGINS", "*")
    DEBUG_MODE = os.getenv("DEBUG_MODE", "false").lower() == "true"
    API_ENABLE_TIMING_HEADERS = os.getenv("API_ENABLE_TIMING_HEADERS", "true").lower() in ("true", "1", "t", "yes", "y")
    API_SLOW_REQUEST_MS = int(os.getenv("API_SLOW_REQUEST_MS", "120") or 120)
    API_DEFAULT_CACHE_CONTROL = os.getenv("API_DEFAULT_CACHE_CONTROL", "no-store")
    TRUST_PROXY = os.getenv("TRUST_PROXY", "true").lower() in ("true", "1", "t", "yes", "y")

    # Public demo (demo.hashforgamers.com). See docs/PUBLIC_DEMO.md.
    DEMO_LOGIN_ENABLED = os.getenv("DEMO_LOGIN_ENABLED", "true").lower() in ("true", "1", "t", "yes", "y")
    DEMO_VENDOR_IDS = os.getenv("DEMO_VENDOR_IDS", "41,98")
    DEMO_ACCOUNT_ID = os.getenv("DEMO_ACCOUNT_ID", "17")
    # Shown to every demo visitor; only accepted together with a demo token, never stored.
    DEMO_OWNER_PIN = os.getenv("DEMO_OWNER_PIN", "0000")
    DEMO_TOKEN_TTL_MINUTES = int(os.getenv("DEMO_TOKEN_TTL_MINUTES", "120") or 120)
    DEMO_LOGIN_RATE_LIMIT_PER_HOUR = int(os.getenv("DEMO_LOGIN_RATE_LIMIT_PER_HOUR", "10") or 10)
