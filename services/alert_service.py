from sqlalchemy import func

from models import db
from models.alert import Alert, AlertThreshold
from models.server import CloudServer


class AlertService:
    """Service for evaluating metric thresholds and managing alert lifecycles."""

    METRIC_KEY_ALIASES = {
        'cpu': 'cpu_usage',
        'cpu_usage': 'cpu_usage',
        'memory': 'memory_usage',
        'memory_usage': 'memory_usage',
        'disk': 'disk_usage',
        'disk_usage': 'disk_usage',
        'network_in': 'network_in',
        'network_out': 'network_out',
        'disk_read': 'disk_read',
        'disk_write': 'disk_write',
    }

    @staticmethod
    def _extract_metric_value(metrics_dict, metric_name):
        """Resolve a metric value from metrics_dict supporting short and full metric names."""
        if not metrics_dict:
            return None

        if metric_name in metrics_dict:
            return metrics_dict.get(metric_name)

        normalized = metric_name.strip().lower()
        alias_key = AlertService.METRIC_KEY_ALIASES.get(normalized)
        if alias_key and alias_key in metrics_dict:
            return metrics_dict.get(alias_key)

        for key, val in metrics_dict.items():
            if key.lower() == normalized:
                return val
        return None

    @staticmethod
    def check_thresholds(server_id, metrics_dict):
        """Check a metric dict against active thresholds, create Alert records for violations, and return them."""
        if not metrics_dict:
            return []

        active_thresholds = AlertThreshold.query.filter_by(is_active=True).all()
        if not active_thresholds:
            return []

        server = db.session.get(CloudServer, server_id)
        server_label = server.server_name if server else f'Server #{server_id}'
        new_alerts = []

        for threshold in active_thresholds:
            raw_value = AlertService._extract_metric_value(metrics_dict, threshold.metric_name)
            if raw_value is None:
                continue

            try:
                metric_value = float(raw_value)
            except (TypeError, ValueError):
                continue

            severity = None
            threshold_value = None

            if metric_value >= threshold.critical_threshold:
                severity = 'critical'
                threshold_value = threshold.critical_threshold
            elif metric_value >= threshold.warning_threshold:
                severity = 'warning'
                threshold_value = threshold.warning_threshold

            if severity is None:
                continue

            message = (
                f'{severity.upper()}: {server_label} {threshold.metric_name} '
                f'is {metric_value:.2f} (threshold: {threshold_value:.2f})'
            )

            alert = Alert(
                server_id=server_id,
                metric_name=threshold.metric_name,
                metric_value=round(metric_value, 2),
                threshold_value=threshold_value,
                severity=severity,
                message=message,
            )
            db.session.add(alert)
            new_alerts.append(alert)

        if new_alerts:
            db.session.commit()

        return new_alerts

    @staticmethod
    def get_unresolved_alerts(server_id=None):
        """Query unresolved alerts, optionally filtered by server_id."""
        query = Alert.query.filter_by(is_resolved=False)
        if server_id is not None:
            query = query.filter_by(server_id=server_id)
        return query.order_by(Alert.created_at.desc()).all()

    @staticmethod
    def resolve_alert(alert_id):
        """Mark an alert as resolved with the current timestamp."""
        alert = db.session.get(Alert, alert_id)
        if alert is None:
            return None

        if not alert.is_resolved:
            alert.resolve()
            db.session.commit()
        return alert

    @staticmethod
    def get_alert_statistics():
        """Return alert counts grouped by severity along with total, resolved, and unresolved counts."""
        total = Alert.query.count()
        resolved = Alert.query.filter_by(is_resolved=True).count()
        unresolved = total - resolved

        severity_rows = (
            db.session.query(Alert.severity, func.count(Alert.id))
            .group_by(Alert.severity)
            .all()
        )
        by_severity = {'critical': 0, 'warning': 0, 'info': 0}
        for severity, count in severity_rows:
            if severity:
                by_severity[severity.lower()] = count

        unresolved_rows = (
            db.session.query(Alert.severity, func.count(Alert.id))
            .filter(Alert.is_resolved.is_(False))
            .group_by(Alert.severity)
            .all()
        )
        unresolved_by_severity = {'critical': 0, 'warning': 0, 'info': 0}
        for severity, count in unresolved_rows:
            if severity:
                unresolved_by_severity[severity.lower()] = count

        return {
            'total': total,
            'resolved': resolved,
            'unresolved': unresolved,
            'by_severity': by_severity,
            'unresolved_by_severity': unresolved_by_severity,
        }

    @staticmethod
    def get_recent_alerts(limit=10):
        """Return the most recent alerts up to the specified limit."""
        return Alert.query.order_by(Alert.created_at.desc()).limit(limit).all()
