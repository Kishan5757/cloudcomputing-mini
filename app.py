import os
from datetime import datetime
from flask import Flask, redirect, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from werkzeug.middleware.proxy_fix import ProxyFix
from dotenv import load_dotenv

load_dotenv()


def _resolve_config_name(config_name=None):
    """Determine configuration environment from argument or deployment env vars."""
    if config_name:
        return config_name
    env_config = os.environ.get('FLASK_CONFIG')
    if env_config:
        return env_config
    is_prod_env = (
        os.environ.get('FLASK_ENV', '').lower() == 'production'
        or any(
            os.environ.get(var)
            for var in (
                'RENDER',
                'RAILWAY_ENVIRONMENT',
                'VERCEL',
                'DYNO',
                'FLY_APP_NAME',
                'PYTHONANYWHERE_DOMAIN',
            )
        )
    )
    return 'production' if is_prod_env else 'development'


def create_app(config_name=None):
    app = Flask(__name__)

    resolved_config = _resolve_config_name(config_name)
    from config.settings import config
    app.config.from_object(config[resolved_config])

    # Support reverse proxies (Render, Railway, Vercel, Nginx, AWS ALB)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    try:
        os.makedirs(app.instance_path, exist_ok=True)
    except OSError:
        pass

    # Initialize extensions
    from models import db, login_manager
    db.init_app(app)
    login_manager.init_app(app)

    # Register blueprints
    from routes.auth import auth_bp
    from routes.dashboard import dashboard_bp
    from routes.monitoring import monitoring_bp
    from routes.alerts import alerts_bp
    from routes.reports import reports_bp
    from routes.api import api_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(monitoring_bp)
    app.register_blueprint(alerts_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(api_bp, url_prefix='/api')

    # Create tables and seed initial demo data when empty
    with app.app_context():
        from models.user import User
        from models.server import CloudServer
        from models.metrics import ResourceMetric
        from models.alert import Alert, AlertThreshold, MonitoringReport
        db.create_all()
        _create_defaults(db)

    # Root route
    @app.route('/')
    def index():
        if current_user.is_authenticated:
            return redirect(url_for('dashboard.index'))
        return redirect(url_for('auth.login'))

    # Lightweight platform health check
    @app.route('/health')
    def health():
        return {'status': 'ok', 'service': 'CloudMonitor'}, 200

    # Context processor for templates
    @app.context_processor
    def inject_now():
        return dict(now=datetime.utcnow())

    return app


def _create_defaults(db):
    """Ensure baseline demo users, servers, thresholds, and initial telemetry exist."""
    from models.user import User
    from models.alert import AlertThreshold
    from models.server import CloudServer
    from services.monitoring_service import seed_initial_data

    try:
        if User.query.first() is None:
            seed_initial_data()
            return

        if not User.query.filter_by(username='admin').first():
            admin = User(username='admin', email='admin@cloudmonitor.local', role='admin')
            admin.set_password('admin123')
            db.session.add(admin)

        if not AlertThreshold.query.first():
            defaults = [
                AlertThreshold(metric_name='cpu_usage', warning_threshold=70.0, critical_threshold=90.0),
                AlertThreshold(metric_name='memory_usage', warning_threshold=75.0, critical_threshold=92.0),
                AlertThreshold(metric_name='disk_usage', warning_threshold=80.0, critical_threshold=95.0),
                AlertThreshold(metric_name='network_in', warning_threshold=100.0, critical_threshold=200.0),
                AlertThreshold(metric_name='network_out', warning_threshold=100.0, critical_threshold=200.0),
            ]
            db.session.add_all(defaults)

        if not CloudServer.query.first():
            servers = [
                CloudServer(server_name='web-server-01', ip_address='10.0.1.10', instance_id='i-sim-web01', server_type='t2.medium', status='running', os_type='Ubuntu 22.04'),
                CloudServer(server_name='api-server-01', ip_address='10.0.1.11', instance_id='i-sim-api01', server_type='t2.micro', status='running', os_type='Amazon Linux 2'),
                CloudServer(server_name='db-server-01', ip_address='10.0.1.12', instance_id='i-sim-db01', server_type='t2.large', status='running', os_type='Ubuntu 22.04'),
                CloudServer(server_name='cache-server-01', ip_address='10.0.1.13', instance_id='i-sim-cache01', server_type='t3.medium', status='running', os_type='Amazon Linux 2'),
                CloudServer(server_name='monitor-server-01', ip_address='10.0.1.14', instance_id='i-sim-mon01', server_type='t2.small', status='stopped', os_type='Ubuntu 20.04'),
            ]
            db.session.add_all(servers)

        db.session.commit()
    except IntegrityError:
        db.session.rollback()


app = create_app()


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=app.config.get('DEBUG', False))
