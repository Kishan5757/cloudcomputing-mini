from datetime import datetime, timedelta

from models import db
from models.metrics import ResourceMetric
from models.server import CloudServer


class RecommendationService:
    """Service for analyzing resource metrics and generating operational recommendations."""

    @staticmethod
    def _build_recommendation(rec_type, title, message, server_name, metric, value, icon):
        return {
            'type': rec_type,
            'title': title,
            'message': message,
            'server_name': server_name,
            'metric': metric,
            'value': value,
            'icon': icon,
        }

    @staticmethod
    def _analyze_server(server):
        recommendations = []
        server_name = server.server_name

        if (server.status or '').lower() == 'stopped':
            recommendations.append(
                RecommendationService._build_recommendation(
                    rec_type='danger',
                    title='Offline Server',
                    message=(
                        f'Offline Server: {server_name} is stopped. '
                        'Verify if intentional or investigate.'
                    ),
                    server_name=server_name,
                    metric='status',
                    value=server.status,
                    icon='fa-power-off',
                )
            )

        cutoff = datetime.utcnow() - timedelta(hours=24)
        metrics = (
            ResourceMetric.query.filter(
                ResourceMetric.server_id == server.id,
                ResourceMetric.timestamp >= cutoff,
            )
            .order_by(ResourceMetric.timestamp.asc())
            .all()
        )
        if not metrics:
            metrics = (
                ResourceMetric.query.filter_by(server_id=server.id)
                .order_by(ResourceMetric.timestamp.desc())
                .limit(50)
                .all()
            )
            metrics.reverse()

        if not metrics:
            return recommendations

        cpu_vals = [m.cpu_usage for m in metrics if m.cpu_usage is not None]
        mem_vals = [m.memory_usage for m in metrics if m.memory_usage is not None]
        disk_vals = [m.disk_usage for m in metrics if m.disk_usage is not None]
        net_in_vals = [m.network_in for m in metrics if m.network_in is not None]

        if cpu_vals:
            avg_cpu = sum(cpu_vals) / len(cpu_vals)
            if avg_cpu > 80:
                recommendations.append(
                    RecommendationService._build_recommendation(
                        rec_type='danger',
                        title='High CPU Alert',
                        message=(
                            f'High CPU Alert: Server {server_name} averaging {avg_cpu:.1f}% CPU. '
                            'Consider upgrading instance type or optimizing workloads.'
                        ),
                        server_name=server_name,
                        metric='cpu_usage',
                        value=round(avg_cpu, 2),
                        icon='fa-microchip',
                    )
                )
            elif avg_cpu < 10:
                recommendations.append(
                    RecommendationService._build_recommendation(
                        rec_type='info',
                        title='Underutilized CPU',
                        message=(
                            f'Underutilized CPU: Server {server_name} averaging only {avg_cpu:.1f}% CPU. '
                            'Consider downsizing to save costs.'
                        ),
                        server_name=server_name,
                        metric='cpu_usage',
                        value=round(avg_cpu, 2),
                        icon='fa-arrow-down',
                    )
                )

            # Trend analysis: compare early half vs recent half of CPU readings
            if len(cpu_vals) >= 6:
                mid = len(cpu_vals) // 2
                early_avg = sum(cpu_vals[:mid]) / mid
                recent_avg = sum(cpu_vals[mid:]) / (len(cpu_vals) - mid)
                growth = recent_avg - early_avg
                if growth >= 15 and recent_avg > 50:
                    recommendations.append(
                        RecommendationService._build_recommendation(
                            rec_type='warning',
                            title='CPU Capacity Planning',
                            message=(
                                f'Increasing CPU Trend: Server {server_name} CPU rose by '
                                f'{growth:.1f}% (from {early_avg:.1f}% to {recent_avg:.1f}%). '
                                'Capacity planning or autoscaling is recommended.'
                            ),
                            server_name=server_name,
                            metric='cpu_usage',
                            value=round(recent_avg, 2),
                            icon='fa-chart-line',
                        )
                    )

        if mem_vals:
            avg_mem = sum(mem_vals) / len(mem_vals)
            if avg_mem > 85:
                recommendations.append(
                    RecommendationService._build_recommendation(
                        rec_type='danger',
                        title='Memory Pressure',
                        message=(
                            f'Memory Pressure: Server {server_name} using {avg_mem:.1f}% memory. '
                            'Consider adding more RAM or optimizing applications.'
                        ),
                        server_name=server_name,
                        metric='memory_usage',
                        value=round(avg_mem, 2),
                        icon='fa-memory',
                    )
                )
            elif avg_mem < 15:
                recommendations.append(
                    RecommendationService._build_recommendation(
                        rec_type='info',
                        title='Memory Underutilized',
                        message=(
                            f'Memory Underutilized: Server {server_name} using only {avg_mem:.1f}% memory. '
                            'Consider downsizing instance.'
                        ),
                        server_name=server_name,
                        metric='memory_usage',
                        value=round(avg_mem, 2),
                        icon='fa-coins',
                    )
                )

        if disk_vals:
            latest_disk = disk_vals[-1]
            if latest_disk > 80:
                recommendations.append(
                    RecommendationService._build_recommendation(
                        rec_type='warning',
                        title='Storage Alert',
                        message=(
                            f'Storage Alert: Server {server_name} disk at {latest_disk:.1f}%. '
                            'Plan for storage expansion or cleanup.'
                        ),
                        server_name=server_name,
                        metric='disk_usage',
                        value=round(latest_disk, 2),
                        icon='fa-hdd',
                    )
                )

        if net_in_vals:
            avg_net_in = sum(net_in_vals) / len(net_in_vals)
            high_net_count = sum(1 for v in net_in_vals if v > 50)
            if avg_net_in > 50 or (high_net_count / len(net_in_vals)) >= 0.6:
                recommendations.append(
                    RecommendationService._build_recommendation(
                        rec_type='warning',
                        title='High Network Traffic',
                        message=(
                            f'High Network Traffic: Server {server_name} receiving '
                            f'{avg_net_in:.1f} MB/s. Review for DDoS or unexpected traffic.'
                        ),
                        server_name=server_name,
                        metric='network_in',
                        value=round(avg_net_in, 2),
                        icon='fa-network-wired',
                    )
                )

        return recommendations

    @staticmethod
    def generate_recommendations(server_id=None):
        """Analyze recent metrics and generate operational recommendations."""
        if server_id is not None:
            server = db.session.get(CloudServer, server_id)
            servers = [server] if server is not None else []
        else:
            servers = CloudServer.query.order_by(CloudServer.server_name.asc()).all()

        recommendations = []
        for server in servers:
            recommendations.extend(RecommendationService._analyze_server(server))

        if servers and not recommendations:
            target_name = servers[0].server_name if len(servers) == 1 else 'All Servers'
            recommendations.append(
                RecommendationService._build_recommendation(
                    rec_type='success',
                    title='Optimal Resource Health',
                    message=(
                        f'All monitored metrics for {target_name} are within healthy operating ranges.'
                    ),
                    server_name=target_name,
                    metric='overall',
                    value=100.0,
                    icon='fa-check-circle',
                )
            )

        return recommendations

    @staticmethod
    def get_cost_optimization_tips():
        """Return general cloud cost optimization recommendations."""
        return [
            RecommendationService._build_recommendation(
                rec_type='info',
                title='Right-Size Underutilized Instances',
                message=(
                    'Review servers consistently below 15% CPU and memory utilization and '
                    'downsize to smaller instance families to reduce monthly compute spend.'
                ),
                server_name='All Servers',
                metric='cpu_usage',
                value=None,
                icon='fa-dollar-sign',
            ),
            RecommendationService._build_recommendation(
                rec_type='info',
                title='Use Reserved or Savings Plans',
                message=(
                    'Commit steady-state production workloads to 1-year or 3-year savings '
                    'plans to save up to 40-72% compared to on-demand pricing.'
                ),
                server_name='All Servers',
                metric='cost',
                value=None,
                icon='fa-piggy-bank',
            ),
            RecommendationService._build_recommendation(
                rec_type='warning',
                title='Schedule Non-Production Shutdowns',
                message=(
                    'Automate stop/start schedules for development and staging servers outside '
                    'business hours to eliminate idle compute charges.'
                ),
                server_name='Non-Production',
                metric='server_uptime',
                value=None,
                icon='fa-clock',
            ),
            RecommendationService._build_recommendation(
                rec_type='info',
                title='Clean Up Unattached Volumes and Snapshots',
                message=(
                    'Audit EBS volumes and old snapshots periodically and archive cold data '
                    'to lower-cost object storage tiers.'
                ),
                server_name='Storage',
                metric='disk_usage',
                value=None,
                icon='fa-broom',
            ),
        ]

    @staticmethod
    def get_security_recommendations():
        """Return cloud infrastructure security best practice recommendations."""
        return [
            RecommendationService._build_recommendation(
                rec_type='warning',
                title='Enforce Least-Privilege IAM Policies',
                message=(
                    'Audit IAM roles attached to cloud instances and remove wildcard permissions '
                    'to limit lateral movement risk.'
                ),
                server_name='All Servers',
                metric='security',
                value=None,
                icon='fa-user-shield',
            ),
            RecommendationService._build_recommendation(
                rec_type='danger',
                title='Restrict Security Group Ingress',
                message=(
                    'Ensure administrative ports (SSH 22, RDP 3389) are never exposed to '
                    '0.0.0.0/0; require VPN, bastion hosts, or SSM Session Manager.'
                ),
                server_name='All Servers',
                metric='network_in',
                value=None,
                icon='fa-shield-alt',
            ),
            RecommendationService._build_recommendation(
                rec_type='info',
                title='Enable Encryption at Rest and in Transit',
                message=(
                    'Verify all storage volumes, database backups, and TLS endpoints use '
                    'strong encryption and automated key rotation.'
                ),
                server_name='All Servers',
                metric='disk_usage',
                value=None,
                icon='fa-lock',
            ),
            RecommendationService._build_recommendation(
                rec_type='info',
                title='Automate OS and Dependency Patching',
                message=(
                    'Apply security updates on a regular patch window and monitor for '
                    'unexpected outbound or inbound traffic spikes.'
                ),
                server_name='All Servers',
                metric='security',
                value=None,
                icon='fa-sync-alt',
            ),
        ]
