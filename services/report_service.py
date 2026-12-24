import html
import os
import tempfile
from datetime import datetime, timedelta

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from models import db
from models.alert import Alert, MonitoringReport
from models.metrics import ResourceMetric
from models.server import CloudServer
from services.recommendation_service import RecommendationService


class ReportService:
    """Service for compiling monitoring analytics and generating PDF reports."""

    REPORT_WINDOWS = {
        'daily': timedelta(days=1),
        'weekly': timedelta(days=7),
        'monthly': timedelta(days=30),
    }

    METRIC_FIELDS = (
        ('cpu_usage', 'CPU Usage (%)'),
        ('memory_usage', 'Memory Usage (%)'),
        ('disk_usage', 'Disk Usage (%)'),
        ('network_in', 'Network In (MB/s)'),
        ('network_out', 'Network Out (MB/s)'),
        ('disk_read', 'Disk Read (MB/s)'),
        ('disk_write', 'Disk Write (MB/s)'),
    )

    @staticmethod
    def _parse_datetime(value):
        if isinstance(value, datetime):
            return value
        if isinstance(value, str):
            cleaned = value.strip()
            if cleaned.endswith('Z'):
                cleaned = cleaned[:-1]
            return datetime.fromisoformat(cleaned)
        if hasattr(value, 'year') and hasattr(value, 'month') and hasattr(value, 'day'):
            return datetime(value.year, value.month, value.day)
        raise ValueError(f'Unsupported date value: {value}')

    @staticmethod
    def _compute_stats(values):
        if not values:
            return {'avg': 0.0, 'max': 0.0, 'min': 0.0, 'count': 0}
        return {
            'avg': round(sum(values) / len(values), 2),
            'max': round(max(values), 2),
            'min': round(min(values), 2),
            'count': len(values),
        }

    @staticmethod
    def get_report_data(report_type, start_date, end_date):
        """Compile raw metrics, per-server breakdown, alerts, and recommendations for a date range."""
        start_dt = ReportService._parse_datetime(start_date)
        end_dt = ReportService._parse_datetime(end_date)

        metrics = (
            ResourceMetric.query.filter(
                ResourceMetric.timestamp >= start_dt,
                ResourceMetric.timestamp <= end_dt,
            )
            .order_by(ResourceMetric.timestamp.asc())
            .all()
        )
        servers = CloudServer.query.order_by(CloudServer.server_name.asc()).all()
        alerts = (
            Alert.query.filter(
                Alert.created_at >= start_dt,
                Alert.created_at <= end_dt,
            )
            .order_by(Alert.created_at.desc())
            .all()
        )

        summary_stats = {}
        for field, label in ReportService.METRIC_FIELDS:
            vals = [getattr(m, field) for m in metrics if getattr(m, field) is not None]
            stat = ReportService._compute_stats(vals)
            stat['label'] = label
            summary_stats[field] = stat

        metrics_by_server = {}
        for m in metrics:
            metrics_by_server.setdefault(m.server_id, []).append(m)

        alerts_by_server = {}
        for a in alerts:
            alerts_by_server.setdefault(a.server_id, []).append(a)

        server_breakdown = []
        for server in servers:
            srv_metrics = metrics_by_server.get(server.id, [])
            srv_alerts = alerts_by_server.get(server.id, [])
            cpu_vals = [m.cpu_usage for m in srv_metrics if m.cpu_usage is not None]
            mem_vals = [m.memory_usage for m in srv_metrics if m.memory_usage is not None]
            disk_vals = [m.disk_usage for m in srv_metrics if m.disk_usage is not None]
            net_in_vals = [m.network_in for m in srv_metrics if m.network_in is not None]
            net_out_vals = [m.network_out for m in srv_metrics if m.network_out is not None]

            cpu_stat = ReportService._compute_stats(cpu_vals)
            mem_stat = ReportService._compute_stats(mem_vals)
            disk_stat = ReportService._compute_stats(disk_vals)
            net_in_stat = ReportService._compute_stats(net_in_vals)
            net_out_stat = ReportService._compute_stats(net_out_vals)

            server_breakdown.append({
                'server_id': server.id,
                'server_name': server.server_name,
                'server_type': server.server_type or 'N/A',
                'region': server.region,
                'status': server.status,
                'metric_count': len(srv_metrics),
                'avg_cpu': cpu_stat['avg'],
                'max_cpu': cpu_stat['max'],
                'min_cpu': cpu_stat['min'],
                'avg_memory': mem_stat['avg'],
                'max_memory': mem_stat['max'],
                'min_memory': mem_stat['min'],
                'avg_disk': disk_stat['avg'],
                'max_disk': disk_stat['max'],
                'avg_network_in': net_in_stat['avg'],
                'avg_network_out': net_out_stat['avg'],
                'alert_count': len(srv_alerts),
            })

        by_severity = {'critical': 0, 'warning': 0, 'info': 0}
        resolved_count = 0
        for alert in alerts:
            sev = (alert.severity or 'info').lower()
            by_severity[sev] = by_severity.get(sev, 0) + 1
            if alert.is_resolved:
                resolved_count += 1

        alert_summary = {
            'total': len(alerts),
            'resolved': resolved_count,
            'unresolved': len(alerts) - resolved_count,
            'by_severity': by_severity,
            'alerts': [a.to_dict() for a in alerts[:20]],
        }

        recommendations = RecommendationService.generate_recommendations()

        return {
            'report_type': report_type,
            'start_date': start_dt.isoformat(),
            'end_date': end_dt.isoformat(),
            'generated_at': datetime.utcnow().isoformat(),
            'total_metrics': len(metrics),
            'total_servers': len(servers),
            'summary_stats': summary_stats,
            'server_breakdown': server_breakdown,
            'alert_summary': alert_summary,
            'recommendations': recommendations,
        }

    @staticmethod
    def _build_table(data, col_widths=None, header_bg='#1f2937'):
        table = Table(data, colWidths=col_widths, repeatRows=1)
        table.setStyle(
            TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor(header_bg)),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 9),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
                ('TOPPADDING', (0, 0), (-1, 0), 8),
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 8),
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f8fafc')]),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
                ('ALIGN', (1, 1), (-1, -1), 'CENTER'),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 1), (-1, -1), 5),
                ('BOTTOMPADDING', (0, 1), (-1, -1), 5),
            ])
        )
        return table

    @staticmethod
    def get_date_range(report_type, end_dt=None):
        """Return (start_dt, end_dt) UTC window for daily, weekly, or monthly reports."""
        end_time = end_dt or datetime.utcnow()
        key = (report_type or 'daily').strip().lower()
        delta = ReportService.REPORT_WINDOWS.get(key, timedelta(days=1))
        return end_time - delta, end_time

    @staticmethod
    def _write_pdf_document(report_id, report_type_clean, start_dt, end_dt, data):
        """Render the PDF report file to disk and return its file path."""
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        output_dir = os.path.join(base_dir, 'reports', 'generated')
        try:
            os.makedirs(output_dir, exist_ok=True)
            probe = os.path.join(output_dir, '.write_test')
            with open(probe, 'w', encoding='utf-8') as fh:
                fh.write('')
            os.remove(probe)
        except OSError:
            output_dir = os.path.join(tempfile.gettempdir(), 'cloudmonitor_reports')
            os.makedirs(output_dir, exist_ok=True)

        timestamp_str = datetime.utcnow().strftime('%Y%m%d_%H%M%S')
        filename = f'report_{report_id}_{timestamp_str}.pdf'
        file_path = os.path.join(output_dir, filename)

        doc = SimpleDocTemplate(
            file_path,
            pagesize=letter,
            rightMargin=0.6 * inch,
            leftMargin=0.6 * inch,
            topMargin=0.6 * inch,
            bottomMargin=0.6 * inch,
        )
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            'ReportTitle',
            parent=styles['Title'],
            fontSize=20,
            textColor=colors.HexColor('#1f2937'),
            spaceAfter=10,
        )
        section_style = ParagraphStyle(
            'SectionHeading',
            parent=styles['Heading2'],
            fontSize=13,
            textColor=colors.HexColor('#1e40af'),
            spaceBefore=14,
            spaceAfter=6,
        )
        normal_style = styles['Normal']

        story = [
            Paragraph('Cloud Resource Monitoring Report', title_style),
            Paragraph(
                f'<b>Report Type:</b> {html.escape(report_type_clean.title())} &nbsp;&nbsp;|&nbsp;&nbsp; '
                f'<b>Report Period:</b> {start_dt.strftime("%Y-%m-%d %H:%M")} to '
                f'{end_dt.strftime("%Y-%m-%d %H:%M")} UTC',
                normal_style,
            ),
            Paragraph(
                f'<b>Generated At:</b> {datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")} '
                f'&nbsp;&nbsp;|&nbsp;&nbsp; <b>Servers Monitored:</b> {data["total_servers"]} '
                f'&nbsp;&nbsp;|&nbsp;&nbsp; <b>Metric Samples:</b> {data["total_metrics"]}',
                normal_style,
            ),
            Spacer(1, 12),
            Paragraph('Summary Statistics Across All Servers', section_style),
        ]

        summary_rows = [['Metric', 'Average', 'Maximum', 'Minimum', 'Samples']]
        for field, _ in ReportService.METRIC_FIELDS:
            stat = data['summary_stats'].get(field, {})
            summary_rows.append([
                stat.get('label', field),
                f'{stat.get("avg", 0.0):.2f}',
                f'{stat.get("max", 0.0):.2f}',
                f'{stat.get("min", 0.0):.2f}',
                str(stat.get('count', 0)),
            ])
        story.append(
            ReportService._build_table(
                summary_rows,
                col_widths=[2.4 * inch, 1.15 * inch, 1.15 * inch, 1.15 * inch, 1.15 * inch],
            )
        )

        story.append(Spacer(1, 10))
        story.append(Paragraph('Per-Server Breakdown', section_style))
        if data['server_breakdown']:
            server_rows = [[
                'Server', 'Status', 'Avg CPU %', 'Max CPU %',
                'Avg Mem %', 'Avg Disk %', 'Alerts',
            ]]
            for srv in data['server_breakdown']:
                server_rows.append([
                    srv['server_name'],
                    srv['status'],
                    f'{srv["avg_cpu"]:.1f}',
                    f'{srv["max_cpu"]:.1f}',
                    f'{srv["avg_memory"]:.1f}',
                    f'{srv["avg_disk"]:.1f}',
                    str(srv['alert_count']),
                ])
            story.append(
                ReportService._build_table(
                    server_rows,
                    col_widths=[
                        1.7 * inch, 0.9 * inch, 0.9 * inch, 0.9 * inch,
                        0.9 * inch, 0.9 * inch, 0.8 * inch,
                    ],
                )
            )
        else:
            story.append(Paragraph('No registered servers found for this period.', normal_style))

        story.append(Spacer(1, 10))
        story.append(Paragraph('Alert Summary', section_style))
        alert_summary = data['alert_summary']
        by_sev = alert_summary['by_severity']
        alert_overview_rows = [
            ['Total Alerts', 'Resolved', 'Unresolved', 'Critical', 'Warning', 'Info'],
            [
                str(alert_summary['total']),
                str(alert_summary['resolved']),
                str(alert_summary['unresolved']),
                str(by_sev.get('critical', 0)),
                str(by_sev.get('warning', 0)),
                str(by_sev.get('info', 0)),
            ],
        ]
        story.append(
            ReportService._build_table(
                alert_overview_rows,
                col_widths=[1.2 * inch, 1.1 * inch, 1.2 * inch, 1.15 * inch, 1.15 * inch, 1.2 * inch],
            )
        )

        story.append(Spacer(1, 10))
        story.append(Paragraph('Recommendations', section_style))
        recommendations = data.get('recommendations', [])
        if recommendations:
            for rec in recommendations:
                rec_type = html.escape(str(rec.get('type', 'info')).upper())
                rec_title = html.escape(str(rec.get('title', '')))
                rec_server = html.escape(str(rec.get('server_name', '')))
                rec_msg = html.escape(str(rec.get('message', '')))
                rec_line = f'<b>[{rec_type}] {rec_title} ({rec_server}):</b> {rec_msg}'
                story.append(Paragraph(rec_line, normal_style))
                story.append(Spacer(1, 4))
        else:
            story.append(Paragraph('No active recommendations at this time.', normal_style))

        doc.build(story)
        return file_path

    @staticmethod
    def generate_pdf_report(report_type, start_date, end_date, user_id):
        """Generate a PDF monitoring report, save it to disk, and persist a MonitoringReport DB record."""
        start_dt = ReportService._parse_datetime(start_date)
        end_dt = ReportService._parse_datetime(end_date)
        data = ReportService.get_report_data(report_type, start_dt, end_dt)

        report_type_clean = (report_type or 'custom').strip().lower() or 'custom'
        report_name = (
            f'{report_type_clean.title()} Monitoring Report '
            f'({start_dt.strftime("%Y-%m-%d")} to {end_dt.strftime("%Y-%m-%d")})'
        )

        report_record = MonitoringReport(
            report_name=report_name,
            report_type=report_type_clean,
            start_date=start_dt,
            end_date=end_dt,
            file_path='',
            generated_by=user_id,
        )
        db.session.add(report_record)
        db.session.flush()

        file_path = ReportService._write_pdf_document(
            report_record.id, report_type_clean, start_dt, end_dt, data
        )
        report_record.file_path = file_path
        db.session.commit()
        return report_record

    @staticmethod
    def generate_report(report_type='daily', generated_by=None, start_date=None, end_date=None):
        """Generate a daily, weekly, or monthly report using sensible default date windows."""
        report_type_clean = (report_type or 'daily').strip().lower()
        if start_date is None or end_date is None:
            start_dt, end_dt = ReportService.get_date_range(report_type_clean)
        else:
            start_dt = ReportService._parse_datetime(start_date)
            end_dt = ReportService._parse_datetime(end_date)
        return ReportService.generate_pdf_report(report_type_clean, start_dt, end_dt, generated_by)

    @staticmethod
    def generate_summary_report(report_type='daily', generated_by=None):
        """Alias for generate_report to support legacy blueprint callers."""
        return ReportService.generate_report(report_type=report_type, generated_by=generated_by)

    @staticmethod
    def ensure_report_updated(report_type='daily', generated_by=None):
        """Ensure the latest report of a given type ('daily', 'weekly', 'monthly') exists and is up to date."""
        rtype = (report_type or 'daily').strip().lower()
        if rtype not in ReportService.REPORT_WINDOWS:
            rtype = 'daily'

        now = datetime.utcnow()
        latest = (
            MonitoringReport.query.filter_by(report_type=rtype)
            .order_by(MonitoringReport.created_at.desc())
            .first()
        )

        latest_metric = ResourceMetric.query.order_by(ResourceMetric.timestamp.desc()).first()
        latest_alert = Alert.query.order_by(Alert.created_at.desc()).first()
        latest_data_ts = max(
            [ts for ts in (
                latest_metric.timestamp if latest_metric else None,
                latest_alert.created_at if latest_alert else None,
            ) if ts is not None],
            default=None,
        )

        rollover_delta = ReportService.REPORT_WINDOWS[rtype]
        needs_new_period = (
            latest is None
            or latest.end_date is None
            or (
                latest.end_date.date() < now.date()
                if rtype == 'daily'
                else (now - latest.end_date) >= rollover_delta
            )
        )
        if needs_new_period:
            return ReportService.generate_report(report_type=rtype, generated_by=generated_by)

        file_missing = not latest.file_path or not os.path.exists(latest.file_path)
        has_newer_data = (
            latest_data_ts is not None
            and latest.end_date is not None
            and latest_data_ts > latest.end_date
        )

        if file_missing or has_newer_data:
            start_dt, end_dt = ReportService.get_date_range(rtype, end_dt=now)
            data = ReportService.get_report_data(rtype, start_dt, end_dt)
            old_path = latest.file_path
            new_path = ReportService._write_pdf_document(
                latest.id, rtype, start_dt, end_dt, data
            )
            latest.report_name = (
                f'{rtype.title()} Monitoring Report '
                f'({start_dt.strftime("%Y-%m-%d")} to {end_dt.strftime("%Y-%m-%d")})'
            )
            latest.start_date = start_dt
            latest.end_date = end_dt
            latest.file_path = new_path
            latest.created_at = now
            if generated_by is not None and latest.generated_by is None:
                latest.generated_by = generated_by
            db.session.commit()

            if old_path and old_path != new_path and os.path.exists(old_path):
                try:
                    os.remove(old_path)
                except OSError:
                    pass

        return latest

    @staticmethod
    def ensure_reports_updated(generated_by=None):
        """Ensure daily, weekly, and monthly monitoring reports exist and reflect latest data."""
        updated = {}
        for rtype in ('daily', 'weekly', 'monthly'):
            updated[rtype] = ReportService.ensure_report_updated(
                report_type=rtype, generated_by=generated_by
            )
        return updated

    @staticmethod
    def ensure_daily_report_updated(generated_by=None):
        """Ensure today's daily monitoring report exists and reflects the latest metrics/alerts."""
        return ReportService.ensure_report_updated(report_type='daily', generated_by=generated_by)

    @staticmethod
    def list_reports():
        """Return all monitoring reports ordered by creation time descending."""
        return MonitoringReport.query.order_by(MonitoringReport.created_at.desc()).all()


def generate_summary_report(report_type='daily', generated_by=None):
    """Module-level wrapper for generating monitoring summary PDF reports."""
    return ReportService.generate_report(report_type=report_type, generated_by=generated_by)
