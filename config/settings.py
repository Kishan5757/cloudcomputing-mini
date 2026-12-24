import os
import tempfile
from dotenv import load_dotenv

load_dotenv()


def _parse_bool(value, default=False):
    if value is None:
        return default
    return str(value).strip().lower() in ('true', '1', 'yes', 'on')


def _parse_int(value, default):
    if value is None or str(value).strip() == '':
        return default
    return int(value)


def _normalize_database_url(url):
    """Normalize PaaS database URLs for SQLAlchemy 2.x + PyMySQL/psycopg2."""
    if not url:
        return None
    cleaned = url.strip()
    if cleaned.startswith('postgres://'):
        cleaned = 'postgresql+psycopg2://' + cleaned[len('postgres://'):]
    elif cleaned.startswith('postgresql://'):
        cleaned = 'postgresql+psycopg2://' + cleaned[len('postgresql://'):]
    elif cleaned.startswith('mysql://'):
        cleaned = 'mysql+pymysql://' + cleaned[len('mysql://'):]
    return cleaned


def _default_sqlite_uri():
    """Return a writable SQLite URI, falling back to /tmp on read-only serverless hosts."""
    base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
    instance_dir = os.path.join(base_dir, 'instance')
    is_serverless = bool(os.environ.get('VERCEL') or os.environ.get('AWS_LAMBDA_FUNCTION_NAME'))
    if is_serverless:
        return f"sqlite:///{os.path.join(tempfile.gettempdir(), 'cloud_monitor.db')}"
    try:
        os.makedirs(instance_dir, exist_ok=True)
        probe = os.path.join(instance_dir, '.write_test')
        with open(probe, 'w', encoding='utf-8') as fh:
            fh.write('')
        os.remove(probe)
        return 'sqlite:///cloud_monitor.db'
    except OSError:
        return f"sqlite:///{os.path.join(tempfile.gettempdir(), 'cloud_monitor.db')}"


class Config:
    """Base configuration."""

    SECRET_KEY = os.environ.get('SECRET_KEY') or 'dev-secret-key-change-in-production'
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {'pool_pre_ping': True}

    # Session cookie security
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = _parse_bool(os.environ.get('SESSION_COOKIE_SECURE'), default=False)

    # Mail settings
    MAIL_SERVER = os.environ.get('MAIL_SERVER', 'smtp.gmail.com')
    MAIL_PORT = _parse_int(os.environ.get('MAIL_PORT'), 587)
    MAIL_USE_TLS = _parse_bool(os.environ.get('MAIL_USE_TLS'), default=True)
    MAIL_USERNAME = os.environ.get('MAIL_USERNAME')
    MAIL_PASSWORD = os.environ.get('MAIL_PASSWORD')
    MAIL_DEFAULT_SENDER = os.environ.get('MAIL_DEFAULT_SENDER') or os.environ.get('MAIL_USERNAME')

    # AWS settings
    AWS_ACCESS_KEY_ID = os.environ.get('AWS_ACCESS_KEY_ID')
    AWS_SECRET_ACCESS_KEY = os.environ.get('AWS_SECRET_ACCESS_KEY')
    AWS_REGION = os.environ.get('AWS_REGION', 'us-east-1')

    # Monitoring settings
    SIMULATION_MODE = _parse_bool(os.environ.get('SIMULATION_MODE'), default=True)
    ALERT_CHECK_INTERVAL = _parse_int(os.environ.get('ALERT_CHECK_INTERVAL'), 300)


class DevelopmentConfig(Config):
    """Development configuration."""

    DEBUG = True
    SQLALCHEMY_DATABASE_URI = (
        _normalize_database_url(os.environ.get('DATABASE_URL'))
        or _default_sqlite_uri()
    )


class ProductionConfig(Config):
    """Production configuration."""

    DEBUG = False
    SQLALCHEMY_DATABASE_URI = (
        _normalize_database_url(os.environ.get('DATABASE_URL'))
        or _default_sqlite_uri()
    )


class TestingConfig(Config):
    """Testing configuration."""

    TESTING = True
    WTF_CSRF_ENABLED = False
    SQLALCHEMY_DATABASE_URI = (
        _normalize_database_url(os.environ.get('TEST_DATABASE_URL'))
        or 'sqlite:///:memory:'
    )


config = {
    'development': DevelopmentConfig,
    'production': ProductionConfig,
    'testing': TestingConfig,
    'default': DevelopmentConfig,
}
