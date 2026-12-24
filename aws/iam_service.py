"""AWS IAM best practices helper for CloudMonitor.

Demonstrates least-privilege IAM configuration, credential verification,
and permission auditing for CloudWatch and EC2 read-only monitoring.
"""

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

# Minimal read-only permissions required for CloudMonitor
REQUIRED_MONITORING_ACTIONS = [
    'cloudwatch:GetMetricData',
    'cloudwatch:GetMetricStatistics',
    'cloudwatch:ListMetrics',
    'ec2:DescribeInstances',
    'ec2:DescribeInstanceStatus',
]

# Actions that indicate overly broad privileges beyond monitoring
OVERPRIVILEGED_ACTIONS = [
    'iam:*',
    'ec2:*',
    'cloudwatch:*',
    'ec2:TerminateInstances',
    'ec2:RunInstances',
    'iam:CreateUser',
    'iam:AttachUserPolicy',
    '*',
]

LEAST_PRIVILEGE_POLICY_TEMPLATE = {
    'Version': '2012-10-17',
    'Statement': [
        {
            'Sid': 'CloudMonitorReadOnlyCloudWatch',
            'Effect': 'Allow',
            'Action': [
                'cloudwatch:GetMetricData',
                'cloudwatch:GetMetricStatistics',
                'cloudwatch:ListMetrics',
            ],
            'Resource': '*',
        },
        {
            'Sid': 'CloudMonitorReadOnlyEC2',
            'Effect': 'Allow',
            'Action': [
                'ec2:DescribeInstances',
                'ec2:DescribeInstanceStatus',
            ],
            'Resource': '*',
        },
    ],
}


class IAMService:
    """Educational and diagnostic helper for AWS IAM least-privilege monitoring setup."""

    def __init__(self, region=None):
        """Try to initialize boto3 IAM and STS clients."""
        self.region = region or os.environ.get('AWS_DEFAULT_REGION', 'us-east-1')
        self.iam = None
        self.sts = None
        self.ec2 = None
        self.cloudwatch = None
        self.available = False

        if not BOTO3_AVAILABLE:
            logger.warning("boto3 is not installed. IAMService running in offline/educational mode.")
            return

        try:
            session = boto3.Session(region_name=self.region)
            if session.get_credentials() is None:
                logger.warning("AWS credentials not found. IAMService running in offline/educational mode.")
                return

            self.iam = session.client('iam', region_name=self.region)
            self.sts = session.client('sts', region_name=self.region)
            self.ec2 = session.client('ec2', region_name=self.region)
            self.cloudwatch = session.client('cloudwatch', region_name=self.region)
            self.available = True
            logger.info("IAMService initialized successfully")
        except (NoCredentialsError, PartialCredentialsError) as e:
            logger.warning(f"AWS credentials missing or incomplete ({e}). Offline mode enabled.")
            self.available = False
        except (BotoCoreError, ClientError, Exception) as e:
            logger.error(f"Failed to initialize IAMService: {e}")
            self.available = False

    def get_current_user(self):
        """Return current IAM user or assumed role identity information."""
        if not self.available:
            logger.info("IAMService unavailable; returning educational identity guidance.")
            return {
                'available': False,
                'identity': None,
                'recommendation': (
                    "Configure AWS credentials via IAM Role (EC2/ECS instance profile) "
                    "or environment variables / ~/.aws/credentials with least-privilege permissions."
                ),
            }

        try:
            identity = self.sts.get_caller_identity()
            arn = identity.get('Arn', '')
            info = {
                'available': True,
                'account': identity.get('Account'),
                'user_id': identity.get('UserId'),
                'arn': arn,
                'identity_type': 'role' if ':assumed-role/' in arn or ':role/' in arn else 'user',
            }

            if info['identity_type'] == 'user' and ':user/' in arn:
                user_name = arn.split(':user/')[-1].split('/')[-1]
                try:
                    user_resp = self.iam.get_user(UserName=user_name)
                    user_data = user_resp.get('User', {})
                    info['user_name'] = user_data.get('UserName')
                    info['create_date'] = user_data.get('CreateDate').isoformat() if user_data.get('CreateDate') else None
                except ClientError as e:
                    logger.debug(f"Could not fetch detailed IAM user metadata: {e}")

            return info
        except (ClientError, BotoCoreError, Exception) as e:
            logger.error(f"Error getting current IAM user/role: {e}")
            return {
                'available': False,
                'error': str(e),
            }

    def verify_permissions(self):
        """Check whether current credentials have CloudWatch read and EC2 describe permissions."""
        if not self.available:
            logger.info("IAMService unavailable; cannot verify live AWS permissions.")
            return {
                'available': False,
                'cloudwatch_read': False,
                'ec2_describe': False,
                'all_required_granted': False,
                'required_actions': REQUIRED_MONITORING_ACTIONS,
                'recommended_policy': LEAST_PRIVILEGE_POLICY_TEMPLATE,
                'notes': "Running in simulation mode without AWS credentials.",
            }

        results = {
            'available': True,
            'cloudwatch_read': False,
            'ec2_describe': False,
            'details': {},
            'required_actions': REQUIRED_MONITORING_ACTIONS,
            'recommended_policy': LEAST_PRIVILEGE_POLICY_TEMPLATE,
        }

        # Prefer IAM policy simulation when caller ARN supports it
        caller = self.get_current_user()
        arn = caller.get('arn') if isinstance(caller, dict) else None
        if arn and (':user/' in arn or ':role/' in arn):
            try:
                sim = self.iam.simulate_principal_policy(
                    PolicySourceArn=arn,
                    ActionNames=REQUIRED_MONITORING_ACTIONS,
                )
                eval_results = {
                    item['EvalActionName']: item['EvalDecision']
                    for item in sim.get('EvaluationResults', [])
                }
                results['details']['simulation'] = eval_results
                results['cloudwatch_read'] = all(
                    eval_results.get(act) == 'allowed'
                    for act in REQUIRED_MONITORING_ACTIONS
                    if act.startswith('cloudwatch:')
                )
                results['ec2_describe'] = all(
                    eval_results.get(act) == 'allowed'
                    for act in REQUIRED_MONITORING_ACTIONS
                    if act.startswith('ec2:')
                )
                results['all_required_granted'] = results['cloudwatch_read'] and results['ec2_describe']
                return results
            except ClientError as e:
                logger.debug(f"IAM policy simulation unavailable ({e}); falling back to read-only probes.")

        # Fallback: lightweight read-only API checks
        try:
            self.cloudwatch.list_metrics(Namespace='AWS/EC2', MetricName='CPUUtilization')
            results['cloudwatch_read'] = True
            results['details']['cloudwatch_probe'] = 'allowed'
        except ClientError as e:
            results['details']['cloudwatch_probe'] = str(e)
            logger.warning(f"CloudWatch read check failed: {e}")

        try:
            self.ec2.describe_instances(MaxResults=5)
            results['ec2_describe'] = True
            results['details']['ec2_probe'] = 'allowed'
        except ClientError as e:
            results['details']['ec2_probe'] = str(e)
            logger.warning(f"EC2 describe check failed: {e}")

        results['all_required_granted'] = results['cloudwatch_read'] and results['ec2_describe']
        return results

    def check_least_privilege(self):
        """Verify that only necessary monitoring permissions are granted.

        Checks for overly permissive actions (e.g. AdministratorAccess, ec2:*,
        iam:*) and provides least-privilege remediation guidance.
        """
        best_practices = [
            "Attach IAM roles to EC2/ECS instances instead of storing long-lived access keys.",
            "Grant only read-only CloudWatch and EC2 Describe actions.",
            "Restrict permissions with Resource/Condition constraints where possible.",
            "Avoid managed policies like AdministratorAccess or PowerUserAccess for monitoring.",
            "Rotate IAM credentials regularly if static keys must be used.",
        ]

        if not self.available:
            logger.info("IAMService unavailable; returning least-privilege policy guidance.")
            return {
                'available': False,
                'is_least_privilege': None,
                'overprivileged_actions': [],
                'recommended_policy': LEAST_PRIVILEGE_POLICY_TEMPLATE,
                'best_practices': best_practices,
            }

        caller = self.get_current_user()
        arn = caller.get('arn') if isinstance(caller, dict) else None
        report = {
            'available': True,
            'principal_arn': arn,
            'is_least_privilege': None,
            'overprivileged_actions': [],
            'attached_policies': [],
            'recommended_policy': LEAST_PRIVILEGE_POLICY_TEMPLATE,
            'best_practices': best_practices,
        }

        if not arn:
            return report

        try:
            if ':user/' in arn:
                user_name = arn.split(':user/')[-1].split('/')[-1]
                attached = self.iam.list_attached_user_policies(UserName=user_name)
                report['attached_policies'] = [
                    p.get('PolicyName') for p in attached.get('AttachedPolicies', [])
                ]

            if ':user/' in arn or ':role/' in arn:
                sim = self.iam.simulate_principal_policy(
                    PolicySourceArn=arn,
                    ActionNames=OVERPRIVILEGED_ACTIONS,
                )
                allowed_extra = [
                    item['EvalActionName']
                    for item in sim.get('EvaluationResults', [])
                    if item.get('EvalDecision') == 'allowed'
                ]
                report['overprivileged_actions'] = allowed_extra
                report['is_least_privilege'] = len(allowed_extra) == 0
        except ClientError as e:
            logger.warning(f"Could not audit least privilege via IAM API: {e}")
            report['error'] = str(e)

        return report
