"""Alerts blueprint for alert management, resolution, threshold settings, and history."""

from datetime import datetime, timedelta
from functools import wraps

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError

from models import db
from models.alert import Alert, AlertThreshold
from models.server import CloudServer

alerts_bp = Blueprint('alerts', __name__)


def _admin_required(fn):
    """Restrict access to users with the admin role."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for('auth.login'))
        if not current_user.is_admin:
            flash('Administrator privileges are required to access alert settings.', 'danger')
            abort(403)
        return fn(*args, **kwargs)
    return wrapper


def _parse_date(date_str, end_of_day=False):
    """Parse an ISO YYYY-MM-DD or datetime string into a UTC-naive datetime."""
    if not date_str:
        return None
    cleaned = date_str.strip()
    for fmt in ('%Y-%m-%d', '%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M:%S'):
        try:
            dt = datetime.strptime(cleaned, fmt)
            if fmt == '%Y-%m-%d' and end_of_day:
                dt = dt + timedelta(hours=23, minutes=59, seconds=59)
            return dt
        except ValueError:
            continue
    return None


@alerts_bp.route('/alerts')
@login_required
def index():
    """List alerts with severity, resolution status, date range, and server filters."""
    severity = request.args.get('severity', '').strip().lower()
    resolved_param = request.args.get('resolved', '').strip().lower()
    server_id_param = request.args.get('server_id', '').strip()
    start_date_param = request.args.get('start_date', '').strip()
    end_date_param = request.args.get('end_date', '').strip()
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)
    per_page = max(1, min(per_page, 100))

    query = Alert.query

    if severity in ('info', 'warning', 'critical'):
        query = query.filter(Alert.severity == severity)

    if resolved_param in ('resolved', 'true', '1', 'yes'):
        query = query.filter(Alert.is_resolved.is_(True))
    elif resolved_param in ('unresolved', 'active', 'false', '0', 'no'):
        query = query.filter(Alert.is_resolved.is_(False))

    if server_id_param:
        try:
            srv_id = int(server_id_param)
            query = query.filter(Alert.server_id == srv_id)
        except ValueError:
            flash('Invalid server filter ignored.', 'warning')

    start_dt = _parse_date(start_date_param, end_of_day=False)
    end_dt = _parse_date(end_date_param, end_of_day=True)
    if start_dt:
        query = query.filter(Alert.created_at >= start_dt)
    if end_dt:
        query = query.filter(Alert.created_at <= end_dt)

    pagination = query.order_by(Alert.created_at.desc()).paginate(
        page=max(1, page),
        per_page=per_page,
        error_out=False,
    )

    servers = CloudServer.query.order_by(CloudServer.server_name.asc()).all()
    servers_map = {s.id: s for s in servers}
    thresholds = AlertThreshold.query.order_by(AlertThreshold.id.asc()).all()

    return render_template(
        'alerts.html',
        alerts=pagination.items,
        pagination=pagination,
        servers=servers,
        servers_map=servers_map,
        thresholds=thresholds,
        filters={
            'severity': severity,
            'resolved': resolved_param,
            'server_id': server_id_param,
            'start_date': start_date_param,
            'end_date': end_date_param,
        },
    )


@alerts_bp.route('/alerts/resolve/<int:alert_id>', methods=['POST'])
@login_required
def resolve(alert_id):
    """Mark an alert as resolved."""
    alert = Alert.query.get_or_404(alert_id)
    if not alert.is_resolved:
        alert.resolve()
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify({'status': 'error', 'message': 'Database error resolving alert.'}), 500
            flash('Failed to resolve alert due to a database error.', 'danger')
            return redirect(url_for('alerts.index'))

    if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({'status': 'success', 'alert': alert.to_dict()}), 200

    flash(f'Alert #{alert.id} marked as resolved.', 'success')
    return redirect(request.referrer or url_for('alerts.index'))


@alerts_bp.route('/alerts/settings', methods=['GET', 'POST'])
@login_required
@_admin_required
def settings():
    """View and update alert threshold settings (admin only)."""
    if request.method == 'POST':
        thresholds = AlertThreshold.query.order_by(AlertThreshold.id.asc()).all()
        updated_count = 0

        # Case 1: Single threshold update via threshold_id or metric_name
        threshold_id = request.form.get('threshold_id')
        metric_name = request.form.get('metric_name')
        if threshold_id or metric_name:
            rule = (
                AlertThreshold.query.get(int(threshold_id))
                if threshold_id and threshold_id.isdigit()
                else AlertThreshold.query.filter_by(metric_name=metric_name).first()
            )
            if rule is None:
                flash('Threshold rule not found.', 'danger')
                return redirect(url_for('alerts.settings'))
            try:
                warn_val = float(request.form.get('warning_threshold', rule.warning_threshold))
                crit_val = float(request.form.get('critical_threshold', rule.critical_threshold))
            except ValueError:
                flash('Threshold values must be valid numbers.', 'danger')
                return redirect(url_for('alerts.settings'))

            if warn_val < 0 or crit_val < 0 or warn_val >= crit_val:
                flash('Warning threshold must be non-negative and less than critical threshold.', 'warning')
                return redirect(url_for('alerts.settings'))

            rule.warning_threshold = warn_val
            rule.critical_threshold = crit_val
            if 'is_active' in request.form:
                rule.is_active = str(request.form.get('is_active')).lower() in ('true', '1', 'on', 'yes')
            updated_count = 1
        else:
            # Case 2: Bulk threshold update keyed by threshold ID
            for rule in thresholds:
                warn_key = f'warning_{rule.id}'
                crit_key = f'critical_{rule.id}'
                if warn_key in request.form or crit_key in request.form:
                    try:
                        warn_val = float(request.form.get(warn_key, rule.warning_threshold))
                        crit_val = float(request.form.get(crit_key, rule.critical_threshold))
                    except ValueError:
                        flash(f'Invalid numeric threshold for {rule.metric_name}.', 'danger')
                        return redirect(url_for('alerts.settings'))

                    if warn_val < 0 or crit_val < 0 or warn_val >= crit_val:
                        flash(
                            f'For {rule.metric_name}, warning must be non-negative and lower than critical.',
                            'warning',
                        )
                        return redirect(url_for('alerts.settings'))

                    rule.warning_threshold = warn_val
                    rule.critical_threshold = crit_val
                    active_key = f'active_{rule.id}'
                    if active_key in request.form or 'bulk_update' in request.form:
                        rule.is_active = active_key in request.form
                    updated_count += 1

        try:
            db.session.commit()
            if updated_count > 0:
                flash(f'Updated {updated_count} alert threshold rule(s).', 'success')
            else:
                flash('No threshold changes were submitted.', 'info')
        except SQLAlchemyError:
            db.session.rollback()
            flash('Failed to save threshold settings.', 'danger')

        return redirect(url_for('alerts.settings'))

    thresholds = AlertThreshold.query.order_by(AlertThreshold.id.asc()).all()
    return render_template('alert_settings.html', thresholds=thresholds)


@alerts_bp.route('/alerts/history')
@login_required
def history():
    """Display historical alert analytics and chart series."""
    days = request.args.get('days', 30, type=int)
    days = max(1, min(days, 365))
    since = datetime.utcnow() - timedelta(days=days)

    alerts_list = (
        Alert.query.filter(Alert.created_at >= since)
        .order_by(Alert.created_at.desc())
        .all()
    )
    servers_map = {s.id: s for s in CloudServer.query.all()}

    severity_counts = {'critical': 0, 'warning': 0, 'info': 0}
    metric_counts = {}
    server_counts = {}
    daily_counts = {}

    for i in range(days):
        day_label = (since + timedelta(days=i + 1)).strftime('%Y-%m-%d')
        daily_counts[day_label] = {'critical': 0, 'warning': 0, 'total': 0}

    for alert in alerts_list:
        sev = (alert.severity or 'warning').lower()
        severity_counts[sev] = severity_counts.get(sev, 0) + 1
        metric_counts[alert.metric_name] = metric_counts.get(alert.metric_name, 0) + 1

        srv_name = servers_map[alert.server_id].server_name if alert.server_id in servers_map else f'Server {alert.server_id}'
        server_counts[srv_name] = server_counts.get(srv_name, 0) + 1

        if alert.created_at:
            day_key = alert.created_at.strftime('%Y-%m-%d')
            if day_key not in daily_counts:
                daily_counts[day_key] = {'critical': 0, 'warning': 0, 'total': 0}
            daily_counts[day_key]['total'] += 1
            if sev in ('critical', 'warning'):
                daily_counts[day_key][sev] += 1

    sorted_days = sorted(daily_counts.keys())
    chart_data = {
        'labels': sorted_days,
        'totals': [daily_counts[d]['total'] for d in sorted_days],
        'critical': [daily_counts[d]['critical'] for d in sorted_days],
        'warning': [daily_counts[d]['warning'] for d in sorted_days],
        'severity_counts': severity_counts,
        'metric_counts': metric_counts,
        'server_counts': server_counts,
    }

    total_alerts = Alert.query.count()
    resolved_count = Alert.query.filter_by(is_resolved=True).count()
    unresolved_count = total_alerts - resolved_count

    return render_template(
        'alert_history.html',
        alerts=alerts_list,
        servers_map=servers_map,
        chart_data=chart_data,
        days=days,
        total_alerts=total_alerts,
        resolved_count=resolved_count,
        unresolved_count=unresolved_count,
        severity_counts=severity_counts,
    )
