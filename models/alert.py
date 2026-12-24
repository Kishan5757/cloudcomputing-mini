from datetime import datetime

from models import db


class AlertThreshold(db.Model):
    """Configurable warning and critical threshold rules for resource metrics."""

    __tablename__ = 'alert_thresholds'

    id = db.Column(db.Integer, primary_key=True)
    metric_name = db.Column(db.String(50), nullable=False)
    warning_threshold = db.Column(db.Float, nullable=False)
    critical_threshold = db.Column(db.Float, nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    def to_dict(self):
        """Serialize threshold rule to a dictionary."""
        return {
            'id': self.id,
            'metric_name': self.metric_name,
            'warning_threshold': self.warning_threshold,
            'critical_threshold': self.critical_threshold,
            'is_active': self.is_active,
            'created_by': self.created_by,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }

    def __repr__(self):
        return (
            f'<AlertThreshold {self.metric_name} '
            f'warn={self.warning_threshold} crit={self.critical_threshold}>'
        )


class Alert(db.Model):
    """Triggered alert event for a CloudServer."""

    __tablename__ = 'alerts'

    id = db.Column(db.Integer, primary_key=True)
    server_id = db.Column(
        db.Integer,
        db.ForeignKey('cloud_servers.id'),
        nullable=False,
        index=True,
    )
    metric_name = db.Column(db.String(50), nullable=False)
    metric_value = db.Column(db.Float, nullable=False)
    threshold_value = db.Column(db.Float, nullable=False)
    severity = db.Column(db.String(20), nullable=False)
    message = db.Column(db.Text, nullable=False)
    is_resolved = db.Column(db.Boolean, nullable=False, default=False)
    is_notified = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    resolved_at = db.Column(db.DateTime, nullable=True)

    def resolve(self):
        """Mark the alert as resolved and record the resolution timestamp."""
        self.is_resolved = True
        self.resolved_at = datetime.utcnow()

    def to_dict(self):
        """Serialize alert details to a dictionary."""
        return {
            'id': self.id,
            'server_id': self.server_id,
            'metric_name': self.metric_name,
            'metric_value': self.metric_value,
            'threshold_value': self.threshold_value,
            'severity': self.severity,
            'message': self.message,
            'is_resolved': self.is_resolved,
            'is_notified': self.is_notified,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'resolved_at': self.resolved_at.isoformat() if self.resolved_at else None,
        }

    def __repr__(self):
        return f'<Alert {self.severity} server={self.server_id} {self.metric_name}={self.metric_value}>'


class MonitoringReport(db.Model):
    """Metadata for generated monitoring PDF/summary reports."""

    __tablename__ = 'monitoring_reports'

    id = db.Column(db.Integer, primary_key=True)
    report_name = db.Column(db.String(200), nullable=False)
    report_type = db.Column(db.String(50), nullable=False)
    start_date = db.Column(db.DateTime, nullable=False)
    end_date = db.Column(db.DateTime, nullable=False)
    file_path = db.Column(db.String(500), nullable=True)
    generated_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    def to_dict(self):
        """Serialize report metadata to a dictionary."""
        return {
            'id': self.id,
            'report_name': self.report_name,
            'report_type': self.report_type,
            'start_date': self.start_date.isoformat() if self.start_date else None,
            'end_date': self.end_date.isoformat() if self.end_date else None,
            'file_path': self.file_path,
            'generated_by': self.generated_by,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }

    def __repr__(self):
        return f'<MonitoringReport {self.report_name} ({self.report_type})>'
