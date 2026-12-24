import html
import logging
from datetime import datetime

from flask import current_app
from flask_mail import Mail, Message

from models import db
from models.server import CloudServer

logger = logging.getLogger(__name__)


class EmailService:
    """Service for sending alert and summary email notifications via Flask-Mail."""

    def __init__(self, app=None):
        self.app = app
        self.mail = None
        if app is not None:
            self.init_app(app)

    def init_app(self, app):
        """Configure Flask-Mail on the given Flask application."""
        self.app = app
        self.mail = Mail(app)

    def _get_active_app(self):
        if self.app is not None:
            return self.app
        try:
            return current_app._get_current_object()
        except RuntimeError:
            return None

    def _is_mail_configured(self, app):
        if app is None or self.mail is None:
            return False

        if app.config.get('MAIL_SUPPRESS_SEND') or app.config.get('TESTING'):
            return bool(app.config.get('MAIL_SERVER'))

        mail_server = app.config.get('MAIL_SERVER')
        mail_username = app.config.get('MAIL_USERNAME')
        mail_password = app.config.get('MAIL_PASSWORD')
        return bool(mail_server and mail_username and mail_password)

    def _resolve_recipients(self, app, recipients):
        if recipients:
            if isinstance(recipients, str):
                return [recipients]
            return [r for r in recipients if r]

        default_recipient = (
            app.config.get('MAIL_DEFAULT_SENDER')
            or app.config.get('MAIL_USERNAME')
        )
        return [default_recipient] if default_recipient else []

    def send_alert_email(self, alert, recipients=None):
        """Send an HTML email notification for a triggered Alert."""
        app = self._get_active_app()
        if not self._is_mail_configured(app):
            logger.warning(
                'Mail is not configured; skipping alert email notification for alert id=%s.',
                getattr(alert, 'id', None),
            )
            return False

        target_recipients = self._resolve_recipients(app, recipients)
        if not target_recipients:
            logger.warning('No email recipients configured; skipping alert email notification.')
            return False

        try:
            server = getattr(alert, 'server', None)
            if server is None and getattr(alert, 'server_id', None) is not None:
                server = db.session.get(CloudServer, alert.server_id)
            server_name = server.server_name if server else f'Server #{alert.server_id}'

            severity = (alert.severity or 'warning').upper()
            metric_name = alert.metric_name or 'Unknown Metric'
            metric_value = f'{alert.metric_value:.2f}' if alert.metric_value is not None else 'N/A'
            threshold_value = (
                f'{alert.threshold_value:.2f}' if alert.threshold_value is not None else 'N/A'
            )
            timestamp_str = (
                alert.created_at.strftime('%Y-%m-%d %H:%M:%S UTC')
                if getattr(alert, 'created_at', None)
                else datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC')
            )

            badge_color = '#dc3545' if severity == 'CRITICAL' else '#ffc107'
            text_color = '#ffffff' if severity == 'CRITICAL' else '#212529'

            subject = f'[CloudMonitor {severity}] {server_name} - {metric_name} Alert'
            plain_body = (
                f'CloudMonitor Alert Notification\n'
                f'Server: {server_name}\n'
                f'Severity: {severity}\n'
                f'Metric: {metric_name}\n'
                f'Current Value: {metric_value}\n'
                f'Threshold: {threshold_value}\n'
                f'Timestamp: {timestamp_str}\n'
                f'Message: {alert.message}\n'
            )
            html_body = f"""
            <html>
              <body style="font-family: Arial, sans-serif; color: #333; line-height: 1.6;">
                <div style="max-width: 600px; margin: 0 auto; border: 1px solid #e0e0e0; border-radius: 6px; overflow: hidden;">
                  <div style="background-color: #1f2937; color: #ffffff; padding: 16px 20px;">
                    <h2 style="margin: 0; font-size: 18px;">CloudMonitor Alert Notification</h2>
                  </div>
                  <div style="padding: 20px;">
                    <p>
                      <span style="display: inline-block; padding: 4px 10px; border-radius: 4px; background-color: {badge_color}; color: {text_color}; font-weight: bold;">
                        {html.escape(severity)}
                      </span>
                    </p>
                    <table style="width: 100%; border-collapse: collapse; margin-top: 12px;">
                      <tr>
                        <td style="padding: 8px; border-bottom: 1px solid #eee; font-weight: bold;">Server</td>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;">{html.escape(str(server_name))}</td>
                      </tr>
                      <tr>
                        <td style="padding: 8px; border-bottom: 1px solid #eee; font-weight: bold;">Metric</td>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;">{html.escape(str(metric_name))}</td>
                      </tr>
                      <tr>
                        <td style="padding: 8px; border-bottom: 1px solid #eee; font-weight: bold;">Observed Value</td>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;">{html.escape(metric_value)}</td>
                      </tr>
                      <tr>
                        <td style="padding: 8px; border-bottom: 1px solid #eee; font-weight: bold;">Threshold</td>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;">{html.escape(threshold_value)}</td>
                      </tr>
                      <tr>
                        <td style="padding: 8px; border-bottom: 1px solid #eee; font-weight: bold;">Timestamp</td>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;">{html.escape(timestamp_str)}</td>
                      </tr>
                    </table>
                    <p style="margin-top: 16px;">{html.escape(str(alert.message or ''))}</p>
                  </div>
                </div>
              </body>
            </html>
            """

            msg = Message(
                subject=subject,
                recipients=target_recipients,
                body=plain_body,
                html=html_body,
            )
            self.mail.send(msg)

            if hasattr(alert, 'is_notified'):
                alert.is_notified = True
                if alert in db.session:
                    db.session.commit()

            logger.info('Alert email sent for alert id=%s to %s', getattr(alert, 'id', None), target_recipients)
            return True
        except Exception as exc:
            logger.exception('Failed to send alert email for alert id=%s: %s', getattr(alert, 'id', None), exc)
            return False

    def send_daily_summary(self, stats, recipients=None):
        """Send a daily infrastructure monitoring summary email."""
        app = self._get_active_app()
        if not self._is_mail_configured(app):
            logger.warning('Mail is not configured; skipping daily summary email.')
            return False

        target_recipients = self._resolve_recipients(app, recipients)
        if not target_recipients:
            logger.warning('No email recipients configured; skipping daily summary email.')
            return False

        try:
            stats = stats or {}
            date_str = datetime.utcnow().strftime('%Y-%m-%d')
            subject = f'[CloudMonitor] Daily Infrastructure Summary - {date_str}'

            rows_html = ''.join(
                f'<tr>'
                f'<td style="padding: 8px; border-bottom: 1px solid #eee; font-weight: bold;">{html.escape(str(k).replace("_", " ").title())}</td>'
                f'<td style="padding: 8px; border-bottom: 1px solid #eee;">{html.escape(str(v))}</td>'
                f'</tr>'
                for k, v in stats.items()
            )
            plain_lines = [f'{k}: {v}' for k, v in stats.items()]
            plain_body = f'CloudMonitor Daily Summary ({date_str})\n\n' + '\n'.join(plain_lines)

            html_body = f"""
            <html>
              <body style="font-family: Arial, sans-serif; color: #333; line-height: 1.6;">
                <div style="max-width: 600px; margin: 0 auto; border: 1px solid #e0e0e0; border-radius: 6px; overflow: hidden;">
                  <div style="background-color: #1f2937; color: #ffffff; padding: 16px 20px;">
                    <h2 style="margin: 0; font-size: 18px;">CloudMonitor Daily Summary ({html.escape(date_str)})</h2>
                  </div>
                  <div style="padding: 20px;">
                    <table style="width: 100%; border-collapse: collapse;">
                      {rows_html}
                    </table>
                  </div>
                </div>
              </body>
            </html>
            """

            msg = Message(
                subject=subject,
                recipients=target_recipients,
                body=plain_body,
                html=html_body,
            )
            self.mail.send(msg)
            logger.info('Daily summary email sent to %s', target_recipients)
            return True
        except Exception as exc:
            logger.exception('Failed to send daily summary email: %s', exc)
            return False
