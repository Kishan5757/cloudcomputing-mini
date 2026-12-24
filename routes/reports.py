"""Reports blueprint for generating, viewing, and downloading monitoring reports."""

from datetime import timedelta
import logging
import os

from flask import Blueprint, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required

from models import db
from models.alert import Alert, MonitoringReport
from models.metrics import ResourceMetric
from models.server import CloudServer

reports_bp = Blueprint('reports', __name__)
logger = logging.getLogger(__name__)

VALID_REPORT_TYPES = {'daily', 'weekly', 'monthly'}


def _generate_report(report_type, user_id):
    """Generate a PDF monitoring report via ReportService."""
    from services.report_service import ReportService
    return ReportService.generate_report(report_type=report_type, generated_by=user_id)


@reports_bp.route('/reports')
@login_required
def index():
    """Ensure daily, weekly, and monthly reports are up to date and list monitoring reports."""
    try:
        from services.report_service import ReportService
        ReportService.ensure_reports_updated(generated_by=current_user.id)
    except Exception as exc:
        logger.warning(f"Auto-update of monitoring reports failed: {exc}")

    selected_type = (request.args.get('type') or 'all').strip().lower()
    query = MonitoringReport.query
    if selected_type in VALID_REPORT_TYPES:
        query = query.filter_by(report_type=selected_type)
    else:
        selected_type = 'all'

    reports = query.order_by(MonitoringReport.created_at.desc()).all()
    all_counts = {
        'all': MonitoringReport.query.count(),
        'daily': MonitoringReport.query.filter_by(report_type='daily').count(),
        'weekly': MonitoringReport.query.filter_by(report_type='weekly').count(),
        'monthly': MonitoringReport.query.filter_by(report_type='monthly').count(),
    }
    return render_template(
        'reports.html',
        reports=reports,
        selected_type=selected_type,
        report_counts=all_counts,
    )


@reports_bp.route('/reports/generate', methods=['POST'])
@login_required
def generate():
    """Generate a new daily, weekly, or monthly monitoring report and save it to DB."""
    report_type = (
        request.form.get('report_type')
        or (request.get_json(silent=True) or {}).get('report_type')
        or 'daily'
    ).strip().lower()

    if report_type not in VALID_REPORT_TYPES:
        if request.is_json:
            return jsonify({'status': 'error', 'message': 'Invalid report type. Use daily, weekly, or monthly.'}), 400
        flash('Invalid report type selected. Must be daily, weekly, or monthly.', 'warning')
        return redirect(url_for('reports.index'))

    try:
        record = _generate_report(report_type, current_user.id)
    except Exception as exc:
        logger.error(f"Failed to generate {report_type} report: {exc}")
        if request.is_json:
            return jsonify({'status': 'error', 'message': str(exc)}), 500
        flash('Failed to generate report. Please check logs for details.', 'danger')
        return redirect(url_for('reports.index'))

    if request.is_json:
        return jsonify({'status': 'success', 'report': record.to_dict()}), 201

    flash(f'Report "{record.report_name}" generated successfully.', 'success')
    return redirect(url_for('reports.index'))


@reports_bp.route('/reports/download/<int:report_id>')
@login_required
def download(report_id):
    """Download the PDF file for a generated monitoring report."""
    record = MonitoringReport.query.get_or_404(report_id)
    file_path = os.path.abspath(record.file_path) if record.file_path else None
    if not file_path or not os.path.exists(file_path):
        flash('Report PDF file could not be found on disk.', 'danger')
        return redirect(url_for('reports.index'))

    return send_file(
        file_path,
        as_attachment=True,
        download_name=os.path.basename(file_path),
        mimetype='application/pdf',
    )


@reports_bp.route('/reports/view/<int:report_id>')
@login_required
def view(report_id):
    """Render an in-browser view of the report's summary data and metrics."""
    record = MonitoringReport.query.get_or_404(report_id)
    servers = CloudServer.query.order_by(CloudServer.id.asc()).all()
    servers_map = {s.id: s for s in servers}

    metrics_summary = []
    for srv in servers:
        window_metrics = (
            ResourceMetric.query.filter(
                ResourceMetric.server_id == srv.id,
                ResourceMetric.timestamp >= record.start_date,
                ResourceMetric.timestamp <= record.end_date,
            )
            .order_by(ResourceMetric.timestamp.asc())
            .all()
        )
        if window_metrics:
            cpus = [m.cpu_usage for m in window_metrics if m.cpu_usage is not None]
            mems = [m.memory_usage for m in window_metrics if m.memory_usage is not None]
            disks = [m.disk_usage for m in window_metrics if m.disk_usage is not None]
            anomalies = sum(1 for m in window_metrics if m.is_anomaly)
            summary = {
                'server': srv,
                'sample_count': len(window_metrics),
                'avg_cpu': round(sum(cpus) / len(cpus), 2) if cpus else 0.0,
                'max_cpu': round(max(cpus), 2) if cpus else 0.0,
                'avg_memory': round(sum(mems) / len(mems), 2) if mems else 0.0,
                'max_memory': round(max(mems), 2) if mems else 0.0,
                'avg_disk': round(sum(disks) / len(disks), 2) if disks else 0.0,
                'anomaly_count': anomalies,
            }
        else:
            summary = {
                'server': srv,
                'sample_count': 0,
                'avg_cpu': 0.0,
                'max_cpu': 0.0,
                'avg_memory': 0.0,
                'max_memory': 0.0,
                'avg_disk': 0.0,
                'anomaly_count': 0,
            }
        metrics_summary.append(summary)

    window_alerts = (
        Alert.query.filter(
            Alert.created_at >= record.start_date,
            Alert.created_at <= record.end_date,
        )
        .order_by(Alert.created_at.desc())
        .all()
    )

    return render_template(
        'report_view.html',
        report=record,
        servers=servers,
        servers_map=servers_map,
        metrics_summary=metrics_summary,
        alerts=window_alerts,
        file_exists=bool(record.file_path and os.path.exists(record.file_path)),
    )
