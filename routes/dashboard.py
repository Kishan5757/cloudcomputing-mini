"""Dashboard blueprint for infrastructure summary and server health overview."""

from flask import Blueprint, current_app, render_template
from flask_login import login_required

from models.alert import Alert
from models.metrics import ResourceMetric
from models.server import CloudServer

dashboard_bp = Blueprint('dashboard', __name__)


def _determine_server_health(server, latest_metric):
    """Classify a server's current health status from its state and latest metric."""
    if server.status != 'running':
        return 'offline'
    if latest_metric is None:
        return 'unknown'
    if latest_metric.is_anomaly or (
        (latest_metric.cpu_usage or 0) >= 90
        or (latest_metric.memory_usage or 0) >= 92
        or (latest_metric.disk_usage or 0) >= 95
    ):
        return 'critical'
    if (
        (latest_metric.cpu_usage or 0) >= 70
        or (latest_metric.memory_usage or 0) >= 75
        or (latest_metric.disk_usage or 0) >= 80
    ):
        return 'warning'
    return 'healthy'


@dashboard_bp.route('/dashboard')
@login_required
def index():
    """Render the main CloudMonitor dashboard with server and alert summaries."""
    servers = CloudServer.query.order_by(CloudServer.id.asc()).all()

    total_servers = len(servers)
    active_servers = sum(1 for srv in servers if srv.status == 'running')
    offline_servers = total_servers - active_servers

    latest_metrics = {}
    server_health = []
    cpu_values = []
    memory_values = []
    disk_values = []
    anomaly_count = 0

    for srv in servers:
        latest = (
            ResourceMetric.query.filter_by(server_id=srv.id)
            .order_by(ResourceMetric.timestamp.desc())
            .first()
        )
        latest_metrics[srv.id] = latest

        if latest is not None and srv.status == 'running':
            if latest.cpu_usage is not None:
                cpu_values.append(latest.cpu_usage)
            if latest.memory_usage is not None:
                memory_values.append(latest.memory_usage)
            if latest.disk_usage is not None:
                disk_values.append(latest.disk_usage)
            if latest.is_anomaly:
                anomaly_count += 1

        server_health.append({
            'server': srv,
            'latest_metric': latest,
            'health_status': _determine_server_health(srv, latest),
        })

    avg_cpu = round(sum(cpu_values) / len(cpu_values), 2) if cpu_values else 0.0
    avg_memory = round(sum(memory_values) / len(memory_values), 2) if memory_values else 0.0
    avg_disk = round(sum(disk_values) / len(disk_values), 2) if disk_values else 0.0

    recent_alerts = Alert.query.order_by(Alert.created_at.desc()).limit(10).all()
    active_alerts = (
        Alert.query.filter_by(is_resolved=False)
        .order_by(Alert.created_at.desc())
        .all()
    )

    stats = {
        'total_servers': total_servers,
        'active_servers': active_servers,
        'running_servers': active_servers,
        'offline_servers': offline_servers,
        'avg_cpu': avg_cpu,
        'avg_memory': avg_memory,
        'avg_disk': avg_disk,
        'active_alerts_count': len(active_alerts),
        'anomaly_count': anomaly_count,
    }

    return render_template(
        'dashboard.html',
        servers=servers,
        total_servers=total_servers,
        active_servers=active_servers,
        offline_servers=offline_servers,
        avg_cpu=avg_cpu,
        avg_memory=avg_memory,
        avg_disk=avg_disk,
        recent_alerts=recent_alerts,
        active_alerts=active_alerts,
        latest_metrics=latest_metrics,
        server_health=server_health,
        stats=stats,
        simulation_mode=current_app.config.get('SIMULATION_MODE', True),
    )
