"""AWS CloudWatch and EC2 metrics integration service."""

from datetime import datetime, timedelta, timezone
import logging
import os

try:
    import boto3
    from botocore.exceptions import (
        BotoCoreError,
        ClientError,
        NoCredentialsError,
        PartialCredentialsError,
    )
    BOTO3_AVAILABLE = True
except ImportError:
    boto3 = None
    BotoCoreError = ClientError = NoCredentialsError = PartialCredentialsError = Exception
    BOTO3_AVAILABLE = False

logger = logging.getLogger(__name__)


class CloudWatchService:
    """Service wrapper for querying EC2 instances and CloudWatch metrics."""

    def __init__(self, region=None):
        """Initialize boto3 CloudWatch and EC2 clients.

        Falls back to simulation mode (self.available = False) if boto3 is
        unavailable or AWS credentials cannot be resolved.
        """
        self.region = region or os.environ.get('AWS_DEFAULT_REGION', 'us-east-1')
        self.cloudwatch = None
        self.ec2 = None
        self.available = False

        if not BOTO3_AVAILABLE:
            logger.warning("boto3 is not installed. CloudWatchService running in simulation mode.")
            return

        try:
            session = boto3.Session(region_name=self.region)
            credentials = session.get_credentials()
            if credentials is None:
                logger.warning("AWS credentials not found. CloudWatchService running in simulation mode.")
                return

            self.cloudwatch = session.client('cloudwatch', region_name=self.region)
            self.ec2 = session.client('ec2', region_name=self.region)
            self.available = True
            logger.info(f"CloudWatchService initialized for region {self.region}")
        except (NoCredentialsError, PartialCredentialsError) as e:
            logger.warning(f"AWS credentials missing or incomplete ({e}). Simulation mode enabled.")
            self.available = False
        except (BotoCoreError, ClientError, Exception) as e:
            logger.error(f"Failed to initialize AWS CloudWatchService: {e}")
            self.available = False

    def _log_unavailable(self, action):
        """Log a consistent message when running in simulation mode."""
        logger.info(f"CloudWatchService unavailable (simulation mode); cannot {action}.")

    @staticmethod
    def _extract_instance_name(instance):
        """Extract the 'Name' tag from an EC2 instance dict."""
        for tag in instance.get('Tags', []) or []:
            if tag.get('Key') == 'Name':
                return tag.get('Value', '')
        return ''

    def get_ec2_instances(self):
        """List EC2 instances with id, name, type, state, and ip."""
        if not self.available:
            self._log_unavailable("list EC2 instances")
            return None

        try:
            instances = []
            paginator = self.ec2.get_paginator('describe_instances')
            for page in paginator.paginate():
                for reservation in page.get('Reservations', []):
                    for inst in reservation.get('Instances', []):
                        instances.append({
                            'id': inst.get('InstanceId'),
                            'name': self._extract_instance_name(inst) or inst.get('InstanceId'),
                            'type': inst.get('InstanceType'),
                            'state': inst.get('State', {}).get('Name', 'unknown'),
                            'ip': inst.get('PublicIpAddress') or inst.get('PrivateIpAddress'),
                            'private_ip': inst.get('PrivateIpAddress'),
                            'public_ip': inst.get('PublicIpAddress'),
                            'availability_zone': inst.get('Placement', {}).get('AvailabilityZone'),
                        })
            return instances
        except (ClientError, BotoCoreError, Exception) as e:
            logger.error(f"Error listing EC2 instances: {e}")
            return None

    def _get_metric_statistics(
        self,
        namespace,
        metric_name,
        dimensions,
        period=300,
        hours=1,
        statistics=None,
    ):
        """Fetch and format CloudWatch metric statistics."""
        statistics = statistics or ['Average', 'Maximum', 'Minimum']
        end_time = datetime.now(timezone.utc)
        start_time = end_time - timedelta(hours=hours)

        response = self.cloudwatch.get_metric_statistics(
            Namespace=namespace,
            MetricName=metric_name,
            Dimensions=dimensions,
            StartTime=start_time,
            EndTime=end_time,
            Period=period,
            Statistics=statistics,
        )

        raw_points = sorted(
            response.get('Datapoints', []),
            key=lambda dp: dp['Timestamp'],
        )

        datapoints = []
        for dp in raw_points:
            point = {
                'timestamp': dp['Timestamp'].isoformat(),
                'unit': dp.get('Unit'),
            }
            for stat in statistics:
                if stat in dp:
                    point[stat.lower()] = round(float(dp[stat]), 4)
            datapoints.append(point)

        averages = [p['average'] for p in datapoints if 'average' in p]
        latest = datapoints[-1].get('average') if datapoints else None
        overall_avg = round(sum(averages) / len(averages), 4) if averages else None

        return {
            'metric': metric_name,
            'namespace': namespace,
            'unit': datapoints[-1].get('unit') if datapoints else None,
            'latest': latest,
            'average': overall_avg,
            'datapoints': datapoints,
        }

    def _discover_agent_dimensions(self, metric_name, instance_id, extra_filter=None):
        """Discover exact CloudWatch Agent dimensions for an instance metric."""
        filters = [{'Name': 'InstanceId', 'Value': instance_id}]
        if extra_filter:
            filters.extend(extra_filter)

        try:
            resp = self.cloudwatch.list_metrics(
                Namespace='CWAgent',
                MetricName=metric_name,
                Dimensions=filters,
            )
            metrics = resp.get('Metrics', [])
            if metrics:
                return metrics[0].get('Dimensions', filters)
        except (ClientError, BotoCoreError, Exception) as e:
            logger.debug(f"Could not discover CWAgent dimensions for {metric_name}: {e}")

        return [{'Name': 'InstanceId', 'Value': instance_id}]

    def get_cpu_utilization(self, instance_id, period=300, hours=1):
        """Get CPU utilization percentage from AWS/EC2 CloudWatch metrics."""
        if not self.available:
            self._log_unavailable(f"get CPU utilization for {instance_id}")
            return None

        try:
            dimensions = [{'Name': 'InstanceId', 'Value': instance_id}]
            return self._get_metric_statistics(
                namespace='AWS/EC2',
                metric_name='CPUUtilization',
                dimensions=dimensions,
                period=period,
                hours=hours,
            )
        except (ClientError, BotoCoreError, Exception) as e:
            logger.error(f"Error fetching CPU utilization for {instance_id}: {e}")
            return None

    def get_memory_utilization(self, instance_id, period=300, hours=1):
        """Get memory utilization from CloudWatch Agent (CWAgent/mem_used_percent)."""
        if not self.available:
            self._log_unavailable(f"get memory utilization for {instance_id}")
            return None

        try:
            dimensions = self._discover_agent_dimensions('mem_used_percent', instance_id)
            return self._get_metric_statistics(
                namespace='CWAgent',
                metric_name='mem_used_percent',
                dimensions=dimensions,
                period=period,
                hours=hours,
            )
        except (ClientError, BotoCoreError, Exception) as e:
            logger.error(f"Error fetching memory utilization for {instance_id}: {e}")
            return None

    def get_disk_utilization(self, instance_id, period=300, hours=1):
        """Get disk utilization from CloudWatch Agent (CWAgent/disk_used_percent)."""
        if not self.available:
            self._log_unavailable(f"get disk utilization for {instance_id}")
            return None

        try:
            dimensions = self._discover_agent_dimensions(
                'disk_used_percent',
                instance_id,
                extra_filter=[{'Name': 'path', 'Value': '/'}],
            )
            return self._get_metric_statistics(
                namespace='CWAgent',
                metric_name='disk_used_percent',
                dimensions=dimensions,
                period=period,
                hours=hours,
            )
        except (ClientError, BotoCoreError, Exception) as e:
            logger.error(f"Error fetching disk utilization for {instance_id}: {e}")
            return None

    def get_network_metrics(self, instance_id, period=300, hours=1):
        """Get NetworkIn and NetworkOut metrics from AWS/EC2."""
        if not self.available:
            self._log_unavailable(f"get network metrics for {instance_id}")
            return None

        try:
            dimensions = [{'Name': 'InstanceId', 'Value': instance_id}]
            network_in = self._get_metric_statistics(
                namespace='AWS/EC2',
                metric_name='NetworkIn',
                dimensions=dimensions,
                period=period,
                hours=hours,
                statistics=['Average', 'Sum', 'Maximum'],
            )
            network_out = self._get_metric_statistics(
                namespace='AWS/EC2',
                metric_name='NetworkOut',
                dimensions=dimensions,
                period=period,
                hours=hours,
                statistics=['Average', 'Sum', 'Maximum'],
            )
            return {
                'network_in': network_in,
                'network_out': network_out,
            }
        except (ClientError, BotoCoreError, Exception) as e:
            logger.error(f"Error fetching network metrics for {instance_id}: {e}")
            return None

    def get_all_metrics(self, instance_id, period=300, hours=1):
        """Combine CPU, memory, disk, and network metrics into a single dict."""
        if not self.available:
            self._log_unavailable(f"get all metrics for {instance_id}")
            return None

        try:
            cpu = self.get_cpu_utilization(instance_id, period=period, hours=hours)
            memory = self.get_memory_utilization(instance_id, period=period, hours=hours)
            disk = self.get_disk_utilization(instance_id, period=period, hours=hours)
            network = self.get_network_metrics(instance_id, period=period, hours=hours)

            return {
                'instance_id': instance_id,
                'region': self.region,
                'period': period,
                'hours': hours,
                'timestamp': datetime.now(timezone.utc).isoformat(),
                'cpu': cpu,
                'memory': memory,
                'disk': disk,
                'network': network,
            }
        except Exception as e:
            logger.error(f"Error fetching combined metrics for {instance_id}: {e}")
            return None

    def get_instance_status(self, instance_id):
        """Get EC2 instance state and system/instance status checks."""
        if not self.available:
            self._log_unavailable(f"get instance status for {instance_id}")
            return None

        try:
            response = self.ec2.describe_instance_status(
                InstanceIds=[instance_id],
                IncludeAllInstances=True,
            )
            statuses = response.get('InstanceStatuses', [])
            if not statuses:
                return None

            status = statuses[0]
            return {
                'instance_id': status.get('InstanceId'),
                'availability_zone': status.get('AvailabilityZone'),
                'instance_state': status.get('InstanceState', {}).get('Name', 'unknown'),
                'system_status': status.get('SystemStatus', {}).get('Status', 'not-applicable'),
                'instance_status': status.get('InstanceStatus', {}).get('Status', 'not-applicable'),
                'system_details': status.get('SystemStatus', {}).get('Details', []),
                'instance_details': status.get('InstanceStatus', {}).get('Details', []),
            }
        except (ClientError, BotoCoreError, Exception) as e:
            logger.error(f"Error fetching instance status for {instance_id}: {e}")
            return None
