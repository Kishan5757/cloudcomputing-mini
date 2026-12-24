"""Monitoring blueprint for server metric views, detail pages, and AJAX refreshes."""

from datetime import datetime, timedelta
import logging

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from models import db
from models.alert import Alert
from models.metrics import ResourceMetric
from models.server import CloudServer

monitoring_bp = Blueprint('monitoring', __name__)
logger = logging.getLogger(__name__)


def _run_simulation_collection():
    """Generate simulated metrics using SimulationService or the monitoring service."""
    try:
        from services.simulation_service import SimulationService
        sim_service = SimulationService()
        if hasattr(sim_service, 'generate_all_metrics'):
            return sim_service.generate_all_metrics()
        if hasattr(sim_service, 'collect_metrics'):
            return sim_service.collect_metrics()
        if hasattr(sim_service, 'simulate_metrics'):
            return sim_service.simulate_metrics()
    except ImportError:
        pass

    from services.monitoring_service import collect_all_running_metrics
    return collect_all_running_metrics()


def _run_aws_collection():
    """Collect live metrics from AWS CloudWatch with graceful fallback."""
    from services.monitoring_service import collect_all_running_metrics
    return collect_all_running_metrics()


@monitoring_bp.route('/monitoring')
@login_required
def index():
    """List all servers along with their current resource metrics."""
    servers = CloudServer.query.order_by(CloudServer.id.asc()).all()
    server_metrics = []
    latest_metrics = {}

    for srv in servers:
        latest = (
            ResourceMetric.query.filter_by(server_id=srv.id)
            .order_by(ResourceMetric.timestamp.desc())
            .first()
        )
        latest_metrics[srv.id] = latest
        active_alert_count = Alert.query.filter_by(server_id=srv.id, is_resolved=False).count()
        server_metrics.append({
            'server': srv,
            'metric': latest,
            'active_alerts': active_alert_count,
        })

    return render_template(
        'monitoring.html',
        servers=servers,
        server_metrics=server_metrics,
        latest_metrics=latest_metrics,
        simulation_mode=current_app.config.get('SIMULATION_MODE', True),
    )


@monitoring_bp.route('/monitoring/server/<int:server_id>')
@login_required
def server_detail(server_id):
    """Display detailed metrics, recent alerts, and 24h history for a single server."""
    server = CloudServer.query.get_or_404(server_id)
    since = datetime.utcnow() - timedelta(hours=24)

    metrics = (
        ResourceMetric.query.filter(
            ResourceMetric.server_id == server.id,
            ResourceMetric.timestamp >= since,
        )
        .order_by(ResourceMetric.timestamp.asc())
        .all()
    )

    if not metrics:
        metrics = (
            ResourceMetric.query.filter_by(server_id=server.id)
            .order_by(ResourceMetric.timestamp.desc())
            .limit(48)
            .all()
        )
        metrics.reverse()

    latest_metric = metrics[-1] if metrics else None
    server_alerts = (
        Alert.query.filter_by(server_id=server.id)
        .order_by(Alert.created_at.desc())
        .limit(20)
        .all()
    )
    anomaly_count = sum(1 for m in metrics if m.is_anomaly)

    predictions = {}
    if len(metrics) >= 2:
        try:
            from ml.predictor import ResourcePredictor
            predictor = ResourcePredictor()
            predictions = {
                'cpu': predictor.predict_usage(metrics, 'cpu_usage', hours_ahead=24),
                'memory': predictor.predict_usage(metrics, 'memory_usage', hours_ahead=24),
                'disk': predictor.predict_capacity(metrics, 'disk_usage', threshold=90),
            }
        except Exception as exc:
            logger.warning(f"Prediction calculation skipped for server {server.id}: {exc}")

    return render_template(
        'server_detail.html',
        server=server,
        latest_metric=latest_metric,
        metrics=metrics,
        alerts=server_alerts,
        anomaly_count=anomaly_count,
        predictions=predictions,
        simulation_mode=current_app.config.get('SIMULATION_MODE', True),
    )


@monitoring_bp.route('/monitoring/refresh', methods=['POST'])
@login_required
def refresh():
    """Trigger immediate metric collection (simulated or AWS) and return JSON."""
    sim_mode = current_app.config.get('SIMULATION_MODE', True)
    try:
        if sim_mode:
            result = _run_simulation_collection()
        else:
            result = _run_aws_collection()

        payload = result if isinstance(result, dict) else {'result': result}
        return jsonify({
            'status': 'success',
            'simulation_mode': sim_mode,
            'timestamp': datetime.utcnow().isoformat(),
            **payload,
        }), 200
    except Exception as exc:
        logger.error(f"Error refreshing monitoring metrics: {exc}")
        return jsonify({
            'status': 'error',
            'message': 'Failed to refresh monitoring metrics.',
            'error': str(exc),
        }), 500


@monitoring_bp.route('/monitoring/data/<int:server_id>')
@login_required
def server_data(server_id):
    """Return the last 24 hours of metrics for a server as chart-ready JSON."""
    server = CloudServer.query.get_or_404(server_id)
    since = datetime.utcnow() - timedelta(hours=24)

    metrics = (
        ResourceMetric.query.filter(
            ResourceMetric.server_id == server.id,
            ResourceMetric.timestamp >= since,
        )
        .order_by(ResourceMetric.timestamp.asc())
        .all()
    )

    return jsonify({
        'status': 'success',
        'server': server.to_dict(),
        'count': len(metrics),
        'labels': [m.timestamp.strftime('%Y-%m-%d %H:%M') if m.timestamp else '' for m in metrics],
        'cpu_usage': [m.cpu_usage for m in metrics],
        'memory_usage': [m.memory_usage for m in metrics],
        'disk_usage': [m.disk_usage for m in metrics],
        'network_in': [m.network_in for m in metrics],
        'network_out': [m.network_out for m in metrics],
        'metrics': [m.to_dict() for m in metrics],
    }), 200


@monitoring_bp.route('/servers', methods=['GET', 'POST'])
@login_required
def servers():
    """List monitored servers and allow adding new servers."""
    if request.method == 'POST':
        server_name = request.form.get('server_name', '').strip()
        ip_address = request.form.get('ip_address', '').strip() or '10.0.1.99'
        instance_id = request.form.get('instance_id', '').strip() or None
        server_type = request.form.get('server_type', 't2.micro').strip()
        region = request.form.get('region', 'us-east-1').strip()
        os_type = request.form.get('os_type', 'Ubuntu 22.04 LTS').strip()

        if not server_name:
            flash('Server name is required.', 'warning')
            return redirect(url_for('monitoring.servers'))

        from services.monitoring_service import collect_metrics_for_server

        srv = CloudServer(
            server_name=server_name,
            ip_address=ip_address,
            instance_id=instance_id,
            server_type=server_type,
            region=region,
            status='running',
            os_type=os_type,
            added_by=current_user.id if current_user.is_authenticated else None,
        )
        db.session.add(srv)
        db.session.flush()
        collect_metrics_for_server(srv)
        db.session.commit()
        flash(f'Added server "{server_name}" and collected initial metrics.', 'success')
        return redirect(url_for('monitoring.servers'))

    all_servers = CloudServer.query.order_by(CloudServer.id.asc()).all()
    return render_template('servers.html', servers=all_servers)


@monitoring_bp.route('/servers/<int:server_id>/toggle', methods=['POST'])
@login_required
def toggle_server(server_id):
    """Toggle a server between running and stopped states."""
    srv = CloudServer.query.get_or_404(server_id)
    srv.status = 'stopped' if srv.status == 'running' else 'running'
    db.session.commit()
    flash(f'{srv.server_name} is now {srv.status}.', 'info')
    return redirect(url_for('monitoring.servers'))


@monitoring_bp.route('/ml-insights')
@login_required
def ml_insights():
    """Display IsolationForest anomaly insights and LinearRegression capacity forecasts."""
    from services.monitoring_service import get_ml_insights
    data = get_ml_insights()
    return render_template('ml_insights.html', **data)


@monitoring_bp.route('/aws-status')
@login_required
def aws_status():
    """Display AWS CloudWatch connectivity and IAM least-privilege diagnostics."""
    from services.monitoring_service import get_aws_diagnostics
    diag = get_aws_diagnostics()
    return render_template('aws_status.html', **diag)
