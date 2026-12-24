from datetime import datetime

from models import db


class ResourceMetric(db.Model):
    """Time-series resource utilization and anomaly metrics for a CloudServer."""

    __tablename__ = 'resource_metrics'

    id = db.Column(db.Integer, primary_key=True)
    server_id = db.Column(
        db.Integer,
        db.ForeignKey('cloud_servers.id'),
        nullable=False,
        index=True,
    )
    cpu_usage = db.Column(db.Float, nullable=True)
    memory_usage = db.Column(db.Float, nullable=True)
    disk_usage = db.Column(db.Float, nullable=True)
    network_in = db.Column(db.Float, nullable=True)
    network_out = db.Column(db.Float, nullable=True)
    disk_read = db.Column(db.Float, nullable=True)
    disk_write = db.Column(db.Float, nullable=True)
    server_uptime = db.Column(db.Float, nullable=True)
    is_anomaly = db.Column(db.Boolean, nullable=False, default=False)
    anomaly_score = db.Column(db.Float, nullable=True)
    timestamp = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        index=True,
    )

    def to_dict(self):
        """Serialize metric snapshot to a dictionary."""
        return {
            'id': self.id,
            'server_id': self.server_id,
            'cpu_usage': self.cpu_usage,
            'memory_usage': self.memory_usage,
            'disk_usage': self.disk_usage,
            'network_in': self.network_in,
            'network_out': self.network_out,
            'disk_read': self.disk_read,
            'disk_write': self.disk_write,
            'server_uptime': self.server_uptime,
            'is_anomaly': self.is_anomaly,
            'anomaly_score': self.anomaly_score,
            'timestamp': self.timestamp.isoformat() if self.timestamp else None,
        }

    def __repr__(self):
        return f'<ResourceMetric server={self.server_id} cpu={self.cpu_usage}% at {self.timestamp}>'
