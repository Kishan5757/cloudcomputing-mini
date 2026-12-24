"""End-to-end verification tests for CloudMonitor AWS, ML, and Flask routes."""

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from app import create_app
from aws.cloudwatch_service import CloudWatchService
from aws.iam_service import IAMService
from config.settings import _normalize_database_url
from ml.anomaly_detection import AnomalyDetector
from ml.dataset_generator import DatasetGenerator
from ml.predictor import ResourcePredictor


class CloudMonitorTestCase(unittest.TestCase):
    """Test suite covering ML, AWS simulation mode, and Flask web endpoints."""

    def setUp(self):
        self.app = create_app('testing')
        self.client = self.app.test_client()

    def _login_as_admin(self):
        return self.client.post(
            '/login',
            data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True,
        )

    def test_public_routes_and_health(self):
        health = self.client.get('/health')
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.get_json()['status'], 'ok')

        api_health = self.client.get('/api/health')
        self.assertEqual(api_health.status_code, 200)
        self.assertEqual(api_health.get_json()['status'], 'ok')

        for route in ['/', '/login', '/register']:
            resp = self.client.get(route, follow_redirects=True)
            self.assertEqual(resp.status_code, 200, f'Public route {route} failed')

    def test_authenticated_web_pages_return_200(self):
        login_resp = self._login_as_admin()
        self.assertEqual(login_resp.status_code, 200)

        for route in [
            '/dashboard',
            '/monitoring',
            '/servers',
            '/alerts',
            '/alerts/history',
            '/alerts/settings',
            '/ml-insights',
            '/aws-status',
            '/reports',
        ]:
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 200, f'Authenticated route {route} failed')

    def test_api_endpoints(self):
        self._login_as_admin()

        metrics = self.client.get('/api/servers/1/metrics')
        self.assertEqual(metrics.status_code, 200)
        self.assertIn('metrics', metrics.get_json())

        collect = self.client.post('/api/metrics/collect')
        self.assertEqual(collect.status_code, 200)
        self.assertGreaterEqual(collect.get_json()['servers_updated'], 1)

        recs = self.client.get('/api/recommendations')
        self.assertEqual(recs.status_code, 200)
        rec_items = recs.get_json().get('recommendations', [])
        self.assertGreaterEqual(len(rec_items), 1)
        self.assertIn('priority', rec_items[0])
        self.assertIn('description', rec_items[0])

        status = self.client.get('/api/servers/status')
        self.assertEqual(status.status_code, 200)
        self.assertGreaterEqual(status.get_json()['total'], 1)

    def test_ml_pipeline(self):
        gen = DatasetGenerator(random_state=7)
        df = gen.generate_mixed_dataset(normal_ratio=0.9, num_samples=120)
        self.assertEqual(len(df), 120)

        detector = AnomalyDetector(contamination=0.08)
        records = df[['cpu_usage', 'memory_usage', 'disk_usage', 'network_in', 'network_out']].to_dict('records')
        self.assertTrue(detector.train(records))
        results = detector.detect(records[:5])
        self.assertEqual(len(results), 5)

        predictor = ResourcePredictor()
        series = [{'cpu_usage': 30 + i * 2} for i in range(10)]
        self.assertEqual(predictor.get_trend(series, 'cpu_usage'), 'increasing')
        usage = predictor.predict_usage(series, 'cpu_usage', hours_ahead=5)
        self.assertIsNotNone(usage)
        cap = predictor.predict_capacity(series, 'cpu_usage', threshold=90)
        self.assertTrue(cap['will_exceed'])

    def test_aws_simulation_mode(self):
        cw = CloudWatchService(region='us-east-1')
        if not cw.available:
            self.assertIsNone(cw.get_ec2_instances())
            self.assertIsNone(cw.get_all_metrics('i-test'))

        iam = IAMService(region='us-east-1')
        perms = iam.verify_permissions()
        self.assertIn('recommended_policy', perms)

    def test_database_url_normalization(self):
        self.assertEqual(
            _normalize_database_url('postgres://u:p@host:5432/db'),
            'postgresql+psycopg2://u:p@host:5432/db',
        )
        self.assertEqual(
            _normalize_database_url('postgresql://u:p@host:5432/db'),
            'postgresql+psycopg2://u:p@host:5432/db',
        )
        self.assertEqual(
            _normalize_database_url('postgresql+psycopg2://u:p@host:5432/db'),
            'postgresql+psycopg2://u:p@host:5432/db',
        )
        self.assertEqual(
            _normalize_database_url('mysql://u:p@host:3306/db'),
            'mysql+pymysql://u:p@host:3306/db',
        )


if __name__ == '__main__':
    unittest.main()
