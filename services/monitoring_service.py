"""Core monitoring, seeding, alert evaluation, and ML orchestration services."""

from datetime import datetime, timedelta
import logging
import random

from flask import current_app

from aws.cloudwatch_service import CloudWatchService
from aws.iam_service import IAMService
from ml.anomaly_detection import AnomalyDetector
from ml.dataset_generator import DatasetGenerator
from ml.predictor import ResourcePredictor
from models import db
from models.alert import Alert, AlertThreshold
from models.metrics import ResourceMetric
from models.server import CloudServer
from models.user import User

logger = logging.getLogger(__name__)

_detector = AnomalyDetector(contamination=0.05)
_predictor = ResourcePredictor()


def ensure_ml_model_trained():
    """Ensure the AnomalyDetector model is loaded or trained on synthetic data."""
    if _detector.is_trained:
        return
    _detector.load_model()
    if _detector.is_trained:
        return

    generator = DatasetGenerator(random_state=42)
    dataset = generator.generate_mixed_dataset(normal_ratio=0.95, num_samples=500)
    records = dataset[['cpu_usage', 'memory_usage', 'disk_usage', 'network_in', 'network_out']].to_dict(
        orient='records'
    )
    _detector.train(records)


def seed_initial_data():
    """Populate initial demo users, servers, thresholds, metrics, and alerts if empty."""
    if User.query.first() is not None:
        ensure_ml_model_trained()
        return

    admin = User(
        username='admin',
        email='admin@cloudmonitor.local',
        role='admin',
        is_active=True,
    )
    admin.set_password('admin123')

    demo_user = User(
        username='demo_user',
        email='demo@cloudmonitor.local',
        role='user',
        is_active=True,
    )
    demo_user.set_password('user123')

    db.session.add_all([admin, demo_user])
    db.session.flush()

    servers_spec = [
        ('web-server-01', '10.0.1.10', 'i-sim-0a1b2c3d', 't2.micro', 'us-east-1', 'running', 'Ubuntu 22.04 LTS', admin.id),
        ('api-server-01', '10.0.1.20', 'i-sim-1b2c3d4e', 't2.medium', 'us-east-1', 'running', 'Ubuntu 22.04 LTS', admin.id),
        ('db-server-01', '10.0.1.30', 'i-sim-2c3d4e5f', 't2.large', 'us-west-2', 'running', 'Amazon Linux 2023', admin.id),
        ('cache-server-01', '10.0.1.40', 'i-sim-3d4e5f6a', 't3.medium', 'us-east-1', 'running', 'Debian 12', admin.id),
        ('monitor-server-01', '10.0.1.50', 'i-sim-4e5f6a7b', 't2.small', 'eu-west-1', 'stopped', 'Ubuntu 22.04 LTS', demo_user.id),
    ]
    servers = []
    for name, ip, inst_id, stype, region, status, os_type, owner_id in servers_spec:
        srv = CloudServer(
            server_name=name,
            ip_address=ip,
            instance_id=inst_id,
            server_type=stype,
            region=region,
            status=status,
            os_type=os_type,
            added_by=owner_id,
        )
        servers.append(srv)
    db.session.add_all(servers)
    db.session.flush()

    thresholds = [
        AlertThreshold(metric_name='cpu_usage', warning_threshold=70.0, critical_threshold=90.0, created_by=admin.id),
        AlertThreshold(metric_name='memory_usage', warning_threshold=75.0, critical_threshold=92.0, created_by=admin.id),
        AlertThreshold(metric_name='disk_usage', warning_threshold=80.0, critical_threshold=95.0, created_by=admin.id),
        AlertThreshold(metric_name='network_in', warning_threshold=100.0, critical_threshold=200.0, created_by=admin.id),
        AlertThreshold(metric_name='network_out', warning_threshold=100.0, critical_threshold=200.0, created_by=admin.id),
    ]
    db.session.add_all(thresholds)

    ensure_ml_model_trained()

    # Seed 16 historical snapshots (every 2 hours over last 30 hours) per server
    now = datetime.utcnow()
    rng = random.Random(42)
    baselines = {
        'web-server-01': (36.0, 48.0, 39.0, 35.0, 42.0),
        'api-server-01': (52.0, 62.0, 46.0, 58.0, 54.0),
        'db-server-01': (50.0, 70.0, 63.0, 42.0, 56.0),
        'cache-server-01': (24.0, 66.0, 22.0, 76.0, 81.0),
        'monitor-server-01': (18.0, 36.0, 29.0, 15.0, 12.0),
    }

    metric_candidates = []
    for srv in servers:
        base_cpu, base_mem, base_disk, base_nin, base_nout = baselines[srv.server_name]
        for step in range(16):
            ts = now - timedelta(hours=(15 - step) * 2)
            trend_boost = step * 0.45 if srv.server_name == 'db-server-01' else step * 0.12
            is_spike = (srv.server_name == 'api-server-01' and step == 12) or (
                srv.server_name == 'web-server-01' and step == 9
            )

            cpu = round(min(98.5, max(5.0, (93.2 if is_spike else base_cpu + trend_boost + rng.uniform(-6, 7)))), 2)
            mem = round(min(98.0, max(15.0, (91.4 if is_spike else base_mem + trend_boost * 0.6 + rng.uniform(-4, 5)))), 2)
            disk = round(min(97.0, max(10.0, base_disk + step * 0.25 + rng.uniform(-0.3, 0.5))), 2)
            nin = round(max(1.0, (185.0 if is_spike else base_nin + rng.uniform(-10, 12))), 2)
            nout = round(max(1.0, (172.0 if is_spike else base_nout + rng.uniform(-9, 11))), 2)

            metric_candidates.append({
                'server_id': srv.id,
                'cpu_usage': cpu,
                'memory_usage': mem,
                'disk_usage': disk,
                'network_in': nin,
                'network_out': nout,
                'disk_read': round(rng.uniform(3.0, 35.0), 2),
                'disk_write': round(rng.uniform(2.0, 28.0), 2),
                'server_uptime': float(86400 * 14 + step * 7200),
                'timestamp': ts,
            })

    detections = _detector.detect(metric_candidates)
    for item, det in zip(metric_candidates, detections):
        db.session.add(ResourceMetric(
            server_id=item['server_id'],
            cpu_usage=item['cpu_usage'],
            memory_usage=item['memory_usage'],
            disk_usage=item['disk_usage'],
            network_in=item['network_in'],
            network_out=item['network_out'],
            disk_read=item['disk_read'],
            disk_write=item['disk_write'],
            server_uptime=item['server_uptime'],
            is_anomaly=bool(det['is_anomaly']),
            anomaly_score=det['anomaly_score'],
            timestamp=item['timestamp'],
        ))

    sample_alerts = [
        Alert(
            server_id=servers[1].id,
            metric_name='cpu_usage',
            metric_value=93.2,
            threshold_value=90.0,
            severity='critical',
            message='CPU usage on api-server-01 reached 93.2%, exceeding critical threshold of 90.0%.',
            is_resolved=False,
            is_notified=True,
            created_at=now - timedelta(hours=6),
        ),
        Alert(
            server_id=servers[2].id,
            metric_name='memory_usage',
            metric_value=78.4,
            threshold_value=75.0,
            severity='warning',
            message='Memory usage on db-server-01 reached 78.4%, exceeding warning threshold of 75.0%.',
            is_resolved=False,
            is_notified=True,
            created_at=now - timedelta(hours=2),
        ),
        Alert(
            server_id=servers[0].id,
            metric_name='cpu_usage',
            metric_value=92.4,
            threshold_value=90.0,
            severity='critical',
            message='CPU usage on web-server-01 reached 92.4%, exceeding critical threshold of 90.0%.',
            is_resolved=True,
            is_notified=True,
            created_at=now - timedelta(hours=14),
            resolved_at=now - timedelta(hours=12),
        ),
    ]
    db.session.add_all(sample_alerts)
    db.session.commit()
    logger.info("Seeded CloudMonitor initial demo data successfully.")


def _evaluate_thresholds(server, metric):
    """Create Alert rows if a ResourceMetric breaches active AlertThresholds."""
    created_alerts = []
    thresholds = AlertThreshold.query.filter_by(is_active=True).all()
    for rule in thresholds:
        val = getattr(metric, rule.metric_name, None)
        if val is None:
            continue

        severity = None
        threshold_val = None
        if val >= rule.critical_threshold:
            severity = 'critical'
            threshold_val = rule.critical_threshold
        elif val >= rule.warning_threshold:
            severity = 'warning'
            threshold_val = rule.warning_threshold

        if severity:
            alert = Alert(
                server_id=server.id,
                metric_name=rule.metric_name,
                metric_value=round(float(val), 2),
                threshold_value=threshold_val,
                severity=severity,
                message=(
                    f"{rule.metric_name} on {server.server_name} reached {round(float(val), 2)}, "
                    f"exceeding {severity} threshold of {threshold_val}."
                ),
            )
            db.session.add(alert)
            created_alerts.append(alert)
    return created_alerts


def collect_metrics_for_server(server):
    """Collect a fresh ResourceMetric snapshot for a server (CloudWatch or simulated)."""
    ensure_ml_model_trained()
    sim_mode = current_app.config.get('SIMULATION_MODE', True)

    payload = None
    if not sim_mode and server.instance_id and not server.instance_id.startswith('i-sim-'):
        cw = CloudWatchService(region=server.region)
        if cw.available:
            raw = cw.get_all_metrics(server.instance_id, period=300, hours=1)
            if raw:
                payload = {
                    'cpu_usage': (raw.get('cpu') or {}).get('latest') or 0.0,
                    'memory_usage': (raw.get('memory') or {}).get('latest') or 0.0,
                    'disk_usage': (raw.get('disk') or {}).get('latest') or 0.0,
                    'network_in': ((raw.get('network') or {}).get('network_in') or {}).get('latest') or 0.0,
                    'network_out': ((raw.get('network') or {}).get('network_out') or {}).get('latest') or 0.0,
                }

    if payload is None:
        latest = (
            ResourceMetric.query.filter_by(server_id=server.id)
            .order_by(ResourceMetric.timestamp.desc())
            .first()
        )
        base_cpu = latest.cpu_usage if latest and latest.cpu_usage is not None else 35.0
        base_mem = latest.memory_usage if latest and latest.memory_usage is not None else 55.0
        base_disk = latest.disk_usage if latest and latest.disk_usage is not None else 42.0
        base_nin = latest.network_in if latest and latest.network_in is not None else 40.0
        base_nout = latest.network_out if latest and latest.network_out is not None else 38.0

        spike = random.random() < 0.12
        payload = {
            'cpu_usage': round(min(99.0, max(5.0, random.uniform(86.0, 96.5) if spike else base_cpu + random.uniform(-6.0, 6.5))), 2),
            'memory_usage': round(min(98.5, max(15.0, random.uniform(84.0, 95.0) if spike else base_mem + random.uniform(-3.5, 4.0))), 2),
            'disk_usage': round(min(98.0, max(10.0, base_disk + random.uniform(-0.2, 0.6))), 2),
            'network_in': round(max(1.0, random.uniform(140.0, 230.0) if spike else base_nin + random.uniform(-12.0, 12.0)), 2),
            'network_out': round(max(1.0, random.uniform(130.0, 220.0) if spike else base_nout + random.uniform(-10.0, 11.0)), 2),
        }

    detection = _detector.detect([payload])[0]
    metric = ResourceMetric(
        server_id=server.id,
        cpu_usage=payload['cpu_usage'],
        memory_usage=payload['memory_usage'],
        disk_usage=payload['disk_usage'],
        network_in=payload['network_in'],
        network_out=payload['network_out'],
        disk_read=round(random.uniform(2.0, 30.0), 2),
        disk_write=round(random.uniform(1.5, 25.0), 2),
        server_uptime=float(86400 * 15),
        is_anomaly=bool(detection['is_anomaly']),
        anomaly_score=detection['anomaly_score'],
        timestamp=datetime.utcnow(),
    )
    db.session.add(metric)
    alerts = _evaluate_thresholds(server, metric)
    return metric, alerts


def collect_all_running_metrics():
    """Collect a fresh metric snapshot for every running CloudServer."""
    running_servers = CloudServer.query.filter_by(status='running').all()
    collected = []
    new_alerts_count = 0
    for srv in running_servers:
        metric, alerts = collect_metrics_for_server(srv)
        collected.append((srv, metric))
        new_alerts_count += len(alerts)
    db.session.commit()

    try:
        from services.report_service import ReportService
        ReportService.ensure_reports_updated()
    except Exception as exc:
        logger.warning(f"Monitoring reports refresh after metric collection skipped: {exc}")

    return {
        'servers_updated': len(collected),
        'new_alerts': new_alerts_count,
    }


def get_dashboard_context():
    """Aggregate summary stats, latest server metrics, alerts, and ML insights."""
    servers = CloudServer.query.order_by(CloudServer.id.asc()).all()
    latest_metrics = {}
    cpu_values = []
    mem_values = []
    anomaly_count = 0

    for srv in servers:
        latest = (
            ResourceMetric.query.filter_by(server_id=srv.id)
            .order_by(ResourceMetric.timestamp.desc())
            .first()
        )
        latest_metrics[srv.id] = latest
        if latest and srv.status == 'running':
            if latest.cpu_usage is not None:
                cpu_values.append(latest.cpu_usage)
            if latest.memory_usage is not None:
                mem_values.append(latest.memory_usage)
            if latest.is_anomaly:
                anomaly_count += 1

    active_alerts = (
        Alert.query.filter_by(is_resolved=False)
        .order_by(Alert.created_at.desc())
        .all()
    )
    recent_alerts = Alert.query.order_by(Alert.created_at.desc()).limit(10).all()

    return {
        'servers': servers,
        'latest_metrics': latest_metrics,
        'active_alerts': active_alerts,
        'recent_alerts': recent_alerts,
        'stats': {
            'total_servers': len(servers),
            'running_servers': sum(1 for s in servers if s.status == 'running'),
            'active_alerts_count': len(active_alerts),
            'anomaly_count': anomaly_count,
            'avg_cpu': round(sum(cpu_values) / len(cpu_values), 1) if cpu_values else 0.0,
            'avg_memory': round(sum(mem_values) / len(mem_values), 1) if mem_values else 0.0,
        },
        'simulation_mode': current_app.config.get('SIMULATION_MODE', True),
    }


def get_ml_insights():
    """Compute ML anomaly status and linear-regression capacity forecasts for all servers."""
    ensure_ml_model_trained()
    servers = CloudServer.query.order_by(CloudServer.id.asc()).all()
    insights = []

    for srv in servers:
        history = (
            ResourceMetric.query.filter_by(server_id=srv.id)
            .order_by(ResourceMetric.timestamp.asc())
            .all()
        )
        cpu_pred = _predictor.predict_usage(history, 'cpu_usage', hours_ahead=24)
        mem_pred = _predictor.predict_usage(history, 'memory_usage', hours_ahead=24)
        disk_cap = _predictor.predict_capacity(history, 'disk_usage', threshold=90)
        cpu_cap = _predictor.predict_capacity(history, 'cpu_usage', threshold=90)

        anomalies = [m for m in history if m.is_anomaly]
        insights.append({
            'server': srv,
            'sample_count': len(history),
            'anomaly_count': len(anomalies),
            'cpu_prediction': cpu_pred,
            'memory_prediction': mem_pred,
            'disk_capacity': disk_cap,
            'cpu_capacity': cpu_cap,
        })

    return {
        'model_trained': _detector.is_trained,
        'insights': insights,
    }


def get_aws_diagnostics():
    """Inspect CloudWatch and IAM status for the AWS Status view."""
    region = current_app.config.get('AWS_REGION', 'us-east-1')
    cw = CloudWatchService(region=region)
    iam = IAMService(region=region)
    return {
        'region': region,
        'simulation_mode': current_app.config.get('SIMULATION_MODE', True),
        'cloudwatch_available': cw.available,
        'ec2_instances': cw.get_ec2_instances() if cw.available else None,
        'iam_user': iam.get_current_user(),
        'iam_permissions': iam.verify_permissions(),
        'least_privilege': iam.check_least_privilege(),
    }
