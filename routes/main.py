"""Main dashboard, servers, alerts, ML insights, AWS status, and JSON API routes."""

import os

from flask import Blueprint, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user

from models import db
from models.alert import Alert, AlertThreshold, MonitoringReport
from models.metrics import ResourceMetric
from models.server import CloudServer
from services.monitoring_service import (
    collect_all_running_metrics,
    collect_metrics_for_server,
    get_aws_diagnostics,
    get_dashboard_context,
    get_ml_insights,
)
from services.report_service import generate_summary_report

main_bp = Blueprint('main', __name__)


@main_bp.route('/')
def dashboard():
    """Render the main CloudMonitor infrastructure dashboard."""
    ctx = get_dashboard_context()
    return render_template('dashboard.html', **ctx)


@main_bp.route('/servers', methods=['GET', 'POST'])
def servers():
    """List servers and allow adding new monitored servers."""
    if request.method == 'POST':
        server_name = request.form.get('server_name', '').strip()
        ip_address = request.form.get('ip_address', '').strip() or '10.0.1.99'
        instance_id = request.form.get('instance_id', '').strip() or None
        server_type = request.form.get('server_type', 't2.micro').strip()
        region = request.form.get('region', 'us-east-1').strip()
        os_type = request.form.get('os_type', 'Ubuntu 22.04 LTS').strip()

        if not server_name:
            flash('Server name is required.', 'warning')
            return redirect(url_for('main.servers'))

        srv = CloudServer(
            server_name=server_name,
            ip_address=ip_address,
            instance_id=instance_id,
            server_type=server_type,
            region=region,
            status='running',
            os_type=os_type,
        )
        db.session.add(srv)
        db.session.flush()
        collect_metrics_for_server(srv)
        db.session.commit()
        flash(f'Added server "{server_name}" and collected initial metrics.', 'success')
        return redirect(url_for('main.servers'))

    ctx = get_dashboard_context()
    return render_template('servers.html', **ctx)


@main_bp.route('/servers/<int:server_id>/toggle', methods=['POST'])
def toggle_server(server_id):
    """Toggle a server between running and stopped states."""
    srv = CloudServer.query.get_or_404(server_id)
    srv.status = 'stopped' if srv.status == 'running' else 'running'
    db.session.commit()
    flash(f'{srv.server_name} is now {srv.status}.', 'info')
    return redirect(url_for('main.servers'))


@main_bp.route('/alerts')
def alerts():
    """Render active/resolved alerts and configurable alert thresholds."""
    all_alerts = Alert.query.order_by(Alert.created_at.desc()).all()
    thresholds = AlertThreshold.query.order_by(AlertThreshold.id.asc()).all()
    servers_map = {s.id: s for s in CloudServer.query.all()}
    return render_template(
        'alerts.html',
        alerts=all_alerts,
        thresholds=thresholds,
        servers_map=servers_map,
    )


@main_bp.route('/alerts/<int:alert_id>/resolve', methods=['POST'])
def resolve_alert(alert_id):
    """Mark an alert as resolved."""
    alert = Alert.query.get_or_404(alert_id)
    alert.resolve()
    db.session.commit()
    flash(f'Alert #{alert.id} marked as resolved.', 'success')
    return redirect(url_for('main.alerts'))


@main_bp.route('/thresholds/<int:threshold_id>/update', methods=['POST'])
def update_threshold(threshold_id):
    """Update warning and critical thresholds for a metric rule."""
    rule = AlertThreshold.query.get_or_404(threshold_id)
    try:
        warning = float(request.form.get('warning_threshold', rule.warning_threshold))
        critical = float(request.form.get('critical_threshold', rule.critical_threshold))
    except ValueError:
        flash('Threshold values must be numeric.', 'danger')
        return redirect(url_for('main.alerts'))

    if warning >= critical:
        flash('Warning threshold must be lower than critical threshold.', 'warning')
        return redirect(url_for('main.alerts'))

    rule.warning_threshold = warning
    rule.critical_threshold = critical
    db.session.commit()
    flash(f'Updated {rule.metric_name} thresholds.', 'success')
    return redirect(url_for('main.alerts'))


@main_bp.route('/ml-insights')
def ml_insights():
    """Display IsolationForest anomaly insights and LinearRegression forecasts."""
    data = get_ml_insights()
    return render_template('ml_insights.html', **data)


@main_bp.route('/aws-status')
def aws_status():
    """Display AWS CloudWatch connectivity and IAM least-privilege diagnostics."""
    diag = get_aws_diagnostics()
    return render_template('aws_status.html', **diag)


@main_bp.route('/reports', methods=['GET', 'POST'])
def reports():
    """List and generate PDF monitoring reports."""
    if request.method == 'POST':
        report_type = request.form.get('report_type', 'daily')
        user_id = current_user.id if current_user.is_authenticated else None
        record = generate_summary_report(report_type=report_type, generated_by=user_id)
        flash(f'Generated report "{record.report_name}".', 'success')
        return redirect(url_for('main.reports'))

    all_reports = MonitoringReport.query.order_by(MonitoringReport.created_at.desc()).all()
    return render_template('reports.html', reports=all_reports)


@main_bp.route('/reports/<int:report_id>/download')
def download_report(report_id):
    """Download a generated PDF report file."""
    record = MonitoringReport.query.get_or_404(report_id)
    if not record.file_path or not os.path.exists(record.file_path):
        flash('Report file not found on disk.', 'danger')
        return redirect(url_for('main.reports'))
    return send_file(record.file_path, as_attachment=True)


@main_bp.route('/api/health')
def api_health():
    """Health check endpoint."""
    return jsonify({'status': 'ok', 'service': 'CloudMonitor'})


@main_bp.route('/api/metrics/collect', methods=['POST'])
def api_collect_metrics():
    """Trigger immediate metric collection across all running servers."""
    result = collect_all_running_metrics()
    return jsonify({'status': 'ok', **result})


@main_bp.route('/api/servers/<int:server_id>/metrics')
def api_server_metrics(server_id):
    """Return time-series metrics for a server as JSON."""
    srv = CloudServer.query.get_or_404(server_id)
    metrics = (
        ResourceMetric.query.filter_by(server_id=srv.id)
        .order_by(ResourceMetric.timestamp.asc())
        .limit(40)
        .all()
    )
    return jsonify({
        'server': srv.to_dict(),
        'metrics': [m.to_dict() for m in metrics],
    })
