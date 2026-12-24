"""REST API blueprint for AJAX dashboard, metrics, alerts, recommendations, and simulation."""

from datetime import datetime, timedelta
import logging

from flask import Blueprint, jsonify, request
from flask_login import login_required

from models.alert import Alert
from models.metrics import ResourceMetric
from models.server import CloudServer

api_bp = Blueprint('api', __name__)
logger = logging.getLogger(__name__)


_TYPE_TO_PRIORITY = {
    'danger': 'high',
    'warning': 'medium',
    'info': 'low',
    'success': 'low',
}


def _normalize_recommendation(item):
    """Ensure recommendation payloads include both UI (priority/description) and PDF (type/message) keys."""
    rec = dict(item)
    rec_type = rec.get('type') or ('danger' if rec.get('priority') == 'high' else 'warning' if rec.get('priority') == 'medium' else 'info')
    priority = rec.get('priority') or _TYPE_TO_PRIORITY.get(str(rec_type).lower(), 'info')
    description = rec.get('description') or rec.get('message') or ''
    message = rec.get('message') or description
    rec['type'] = rec_type
    rec['priority'] = priority
    rec['description'] = description
    rec['message'] = message
    return rec


def _build_recommendations():
    """Generate actionable infrastructure recommendations via RecommendationService or metrics analysis."""
    try:
        from services.recommendation_service import RecommendationService
        rec_service = RecommendationService()
        if hasattr(rec_service, 'get_recommendations'):
            return [_normalize_recommendation(r) for r in rec_service.get_recommendations()]
        if hasattr(rec_service, 'generate_recommendations'):
            return [_normalize_recommendation(r) for r in rec_service.generate_recommendations()]
    except ImportError:
        pass

    recommendations = []
    servers = CloudServer.query.order_by(CloudServer.id.asc()).all()

    predictor = None
    try:
        from ml.predictor import ResourcePredictor
        predictor = ResourcePredictor()
    except Exception:
        predictor = None

    for srv in servers:
        latest = (
            ResourceMetric.query.filter_by(server_id=srv.id)
            .order_by(ResourceMetric.timestamp.desc())
            .first()
        )
        if srv.status != 'running':
            recommendations.append({
                'server_id': srv.id,
                'server_name': srv.server_name,
                'category': 'availability',
                'priority': 'low',
                'title': f'Stopped instance: {srv.server_name}',
                'description': (
                    f'{srv.server_name} ({srv.server_type or "unknown"}) is currently {srv.status}. '
                    'Verify whether it should be restarted or decommissioned to save storage costs.'
                ),
            })
            continue

        if latest is None:
            recommendations.append({
                'server_id': srv.id,
                'server_name': srv.server_name,
                'category': 'monitoring',
                'priority': 'medium',
                'title': f'No metrics collected for {srv.server_name}',
                'description': 'Trigger a monitoring refresh to begin collecting resource telemetry.',
            })
            continue

        if (latest.cpu_usage or 0) >= 85.0:
            recommendations.append({
                'server_id': srv.id,
                'server_name': srv.server_name,
                'category': 'scaling',
                'priority': 'high',
                'title': f'Scale up CPU capacity on {srv.server_name}',
                'description': (
                    f'CPU usage is at {latest.cpu_usage:.1f}%. Consider vertical scaling from '
                    f'{srv.server_type or "current type"} or adding auto-scaling replicas.'
                ),
            })
        elif (latest.cpu_usage or 0) <= 15.0 and (latest.memory_usage or 0) <= 25.0:
            recommendations.append({
                'server_id': srv.id,
                'server_name': srv.server_name,
                'category': 'cost_optimization',
                'priority': 'medium',
                'title': f'Right-size underutilized instance {srv.server_name}',
                'description': (
                    f'CPU ({latest.cpu_usage:.1f}%) and memory ({latest.memory_usage:.1f}%) are low. '
                    'Downsizing the instance type could reduce compute costs.'
                ),
            })

        if (latest.memory_usage or 0) >= 85.0:
            recommendations.append({
                'server_id': srv.id,
                'server_name': srv.server_name,
                'category': 'performance',
                'priority': 'high',
                'title': f'High memory pressure on {srv.server_name}',
                'description': (
                    f'Memory utilization reached {latest.memory_usage:.1f}%. '
                    'Investigate memory leaks or migrate to a memory-optimized instance.'
                ),
            })

        if (latest.disk_usage or 0) >= 80.0:
            recommendations.append({
                'server_id': srv.id,
                'server_name': srv.server_name,
                'category': 'storage',
                'priority': 'high',
                'title': f'Expand or clean disk on {srv.server_name}',
                'description': f'Disk utilization is {latest.disk_usage:.1f}%. Archive old logs or increase volume size.',
            })

        if latest.is_anomaly:
            recommendations.append({
                'server_id': srv.id,
                'server_name': srv.server_name,
                'category': 'anomaly',
                'priority': 'high',
                'title': f'Investigate ML anomaly on {srv.server_name}',
                'description': (
                    f'Latest telemetry was flagged as anomalous (score={latest.anomaly_score}). '
                    'Inspect running processes and recent traffic spikes.'
                ),
            })

        if predictor is not None:
            history = (
                ResourceMetric.query.filter_by(server_id=srv.id)
                .order_by(ResourceMetric.timestamp.asc())
                .limit(50)
                .all()
            )
            disk_cap = predictor.predict_capacity(history, 'disk_usage', threshold=90)
            if disk_cap and disk_cap.get('will_exceed') and not disk_cap.get('already_exceeded'):
                hours_left = disk_cap.get('hours_until_threshold')
                if hours_left is not None and hours_left <= 72:
                    recommendations.append({
                        'server_id': srv.id,
                        'server_name': srv.server_name,
                        'category': 'capacity_forecast',
                        'priority': 'medium',
                        'title': f'Disk approaching 90% on {srv.server_name}',
                        'description': f'Projected to reach 90% disk usage in {hours_left} hours.',
                    })

    return recommendations


@api_bp.route('/health')
def health():
    """Unauthenticated health check endpoint for load balancers and PaaS probes."""
    return jsonify({'status': 'ok', 'service': 'CloudMonitor'}), 200


@api_bp.route('/metrics/collect', methods=['POST'])
@login_required
def collect_metrics():
    """Trigger immediate metric collection across all running servers."""
    from services.monitoring_service import collect_all_running_metrics
    result = collect_all_running_metrics()
    return jsonify({'status': 'ok', **result}), 200


@api_bp.route('/servers/<int:server_id>/metrics')
@login_required
def server_metrics_by_path(server_id):
    """Return time-series metrics for a server as JSON."""
    server = CloudServer.query.get_or_404(server_id)
    metrics = (
        ResourceMetric.query.filter_by(server_id=server.id)
        .order_by(ResourceMetric.timestamp.asc())
        .limit(40)
        .all()
    )
    return jsonify({
        'status': 'success',
        'server': server.to_dict(),
        'metrics': [m.to_dict() for m in metrics],
    }), 200


@api_bp.route('/metrics/latest')
@login_required
def latest_metrics():
    """Return the most recent metric snapshot for every server."""
    servers = CloudServer.query.order_by(CloudServer.id.asc()).all()
    results = []

    for srv in servers:
        latest = (
            ResourceMetric.query.filter_by(server_id=srv.id)
            .order_by(ResourceMetric.timestamp.desc())
            .first()
        )
        results.append({
            'server_id': srv.id,
            'server_name': srv.server_name,
            'status': srv.status,
            'metric': latest.to_dict() if latest else None,
        })

    return jsonify({
        'status': 'success',
        'count': len(results),
        'timestamp': datetime.utcnow().isoformat(),
        'data': results,
    }), 200


@api_bp.route('/metrics/server/<int:server_id>')
@login_required
def server_metrics(server_id):
    """Return historical metrics for a single server within the requested hours window."""
    server = CloudServer.query.get_or_404(server_id)

    hours_raw = request.args.get('hours', '24')
    try:
        hours = float(hours_raw)
        if hours <= 0 or hours > 8760:
            raise ValueError('Hours out of range')
    except ValueError:
        return jsonify({
            'status': 'error',
            'message': 'Query parameter "hours" must be a positive number between 0 and 8760.',
        }), 400

    since = datetime.utcnow() - timedelta(hours=hours)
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
        'hours': hours,
        'count': len(metrics),
        'metrics': [m.to_dict() for m in metrics],
    }), 200


@api_bp.route('/alerts/count')
@login_required
def alerts_count():
    """Return counts of unresolved alerts grouped by severity."""
    unresolved = Alert.query.filter_by(is_resolved=False).all()
    by_severity = {'critical': 0, 'warning': 0, 'info': 0}

    for alert in unresolved:
        sev = (alert.severity or 'warning').lower()
        by_severity[sev] = by_severity.get(sev, 0) + 1

    return jsonify({
        'status': 'success',
        'total': len(unresolved),
        'critical': by_severity.get('critical', 0),
        'warning': by_severity.get('warning', 0),
        'info': by_severity.get('info', 0),
        'by_severity': by_severity,
    }), 200


@api_bp.route('/servers/status')
@login_required
def servers_status():
    """Return all registered servers with operational status and latest metric summary."""
    servers = CloudServer.query.order_by(CloudServer.id.asc()).all()
    data = []

    for srv in servers:
        latest = (
            ResourceMetric.query.filter_by(server_id=srv.id)
            .order_by(ResourceMetric.timestamp.desc())
            .first()
        )
        unresolved_alerts = Alert.query.filter_by(server_id=srv.id, is_resolved=False).count()
        entry = srv.to_dict()
        entry['unresolved_alerts'] = unresolved_alerts
        entry['latest_metric'] = latest.to_dict() if latest else None
        data.append(entry)

    return jsonify({
        'status': 'success',
        'total': len(data),
        'running': sum(1 for s in servers if s.status == 'running'),
        'stopped': sum(1 for s in servers if s.status != 'running'),
        'servers': data,
    }), 200


@api_bp.route('/recommendations')
@login_required
def recommendations():
    """Return current infrastructure optimization and scaling recommendations."""
    try:
        items = _build_recommendations()
        return jsonify({
            'status': 'success',
            'count': len(items),
            'recommendations': items,
        }), 200
    except Exception as exc:
        logger.error(f"Error generating recommendations: {exc}")
        return jsonify({
            'status': 'error',
            'message': 'Failed to generate recommendations.',
            'error': str(exc),
        }), 500


@api_bp.route('/simulate', methods=['POST'])
@login_required
def simulate():
    """Trigger simulation metric generation across monitored running servers."""
    try:
        from services.monitoring_service import collect_all_running_metrics
        try:
            from services.simulation_service import SimulationService
            sim_service = SimulationService()
            if hasattr(sim_service, 'generate_all_metrics'):
                result = sim_service.generate_all_metrics()
            elif hasattr(sim_service, 'collect_metrics'):
                result = sim_service.collect_metrics()
            else:
                result = collect_all_running_metrics()
        except ImportError:
            result = collect_all_running_metrics()

        payload = result if isinstance(result, dict) else {'result': result}
        return jsonify({
            'status': 'success',
            'message': 'Simulated monitoring data generated successfully.',
            'timestamp': datetime.utcnow().isoformat(),
            **payload,
        }), 200
    except Exception as exc:
        logger.error(f"Simulation trigger failed: {exc}")
        return jsonify({
            'status': 'error',
            'message': 'Failed to generate simulated metrics.',
            'error': str(exc),
        }), 500
