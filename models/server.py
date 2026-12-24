from datetime import datetime

from models import db


class CloudServer(db.Model):
    """Monitored cloud server instance (AWS EC2 or simulated)."""

    __tablename__ = 'cloud_servers'

    id = db.Column(db.Integer, primary_key=True)
    server_name = db.Column(db.String(100), nullable=False)
    ip_address = db.Column(db.String(45), nullable=True)
    instance_id = db.Column(db.String(50), nullable=True)
    server_type = db.Column(db.String(50), nullable=True)
    region = db.Column(db.String(50), nullable=False, default='us-east-1')
    status = db.Column(db.String(20), nullable=False, default='running')
    os_type = db.Column(db.String(50), nullable=False, default='Linux')
    added_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    metrics = db.relationship(
        'ResourceMetric',
        backref='server',
        lazy=True,
        cascade='all, delete-orphan',
    )
    alerts = db.relationship(
        'Alert',
        backref='server',
        lazy=True,
        cascade='all, delete-orphan',
    )

    def to_dict(self):
        """Serialize server details to a dictionary."""
        return {
            'id': self.id,
            'server_name': self.server_name,
            'ip_address': self.ip_address,
            'instance_id': self.instance_id,
            'server_type': self.server_type,
            'region': self.region,
            'status': self.status,
            'os_type': self.os_type,
            'added_by': self.added_by,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }

    def __repr__(self):
        return f'<CloudServer {self.server_name} ({self.status})>'
