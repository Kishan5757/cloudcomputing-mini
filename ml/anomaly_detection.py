import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler
from datetime import datetime, timedelta
import logging
import pickle
import os
import tempfile
import warnings

logger = logging.getLogger(__name__)


class AnomalyDetector:
    def __init__(self, contamination=0.05):
        self.model = IsolationForest(
            n_estimators=100,
            contamination=contamination,
            random_state=42,
            max_samples='auto'
        )
        self.scaler = StandardScaler()
        self.is_trained = False
        self.feature_columns = ['cpu_usage', 'memory_usage', 'disk_usage',
                                'network_in', 'network_out']
        self.model_path = os.path.join(os.path.dirname(__file__), 'trained_model.pkl')

    def prepare_features(self, metrics_data):
        """Convert metrics list/query to feature DataFrame."""
        if isinstance(metrics_data, list):
            df = pd.DataFrame(metrics_data)
        else:
            # Assume SQLAlchemy query result
            df = pd.DataFrame([{
                'cpu_usage': m.cpu_usage,
                'memory_usage': m.memory_usage,
                'disk_usage': m.disk_usage,
                'network_in': m.network_in,
                'network_out': m.network_out,
                'timestamp': m.timestamp
            } for m in metrics_data])

        if df.empty:
            return None
        return df[self.feature_columns].fillna(0)

    def train(self, metrics_data):
        """Train the anomaly detection model on historical data."""
        features = self.prepare_features(metrics_data)
        if features is None or len(features) < 10:
            logger.warning("Not enough data to train anomaly detector")
            return False

        try:
            scaled_features = self.scaler.fit_transform(features)
            self.model.fit(scaled_features)
            self.is_trained = True
            self.save_model()
            logger.info(f"Anomaly detector trained on {len(features)} samples")
            return True
        except Exception as e:
            logger.error(f"Error training anomaly detector: {e}")
            return False

    def detect(self, metrics_data):
        """Detect anomalies in new data. Returns list of dicts with is_anomaly and anomaly_score."""
        if not self.is_trained:
            self.load_model()
            if not self.is_trained:
                # Use simple threshold-based detection as fallback
                return self._threshold_detection(metrics_data)

        features = self.prepare_features(metrics_data)
        if features is None:
            return []

        try:
            scaled_features = self.scaler.transform(features)
            predictions = self.model.predict(scaled_features)
            scores = self.model.decision_function(scaled_features)

            results = []
            for i in range(len(predictions)):
                results.append({
                    'is_anomaly': predictions[i] == -1,
                    'anomaly_score': round(float(-scores[i]), 4),
                    'index': i
                })
            return results
        except Exception as e:
            logger.error(f"Error detecting anomalies: {e}")
            return self._threshold_detection(metrics_data)

    def _threshold_detection(self, metrics_data):
        """Simple threshold-based anomaly detection as fallback."""
        features = self.prepare_features(metrics_data)
        if features is None:
            return []

        results = []
        for i, row in features.iterrows():
            is_anomaly = (
                row['cpu_usage'] > 90 or
                row['memory_usage'] > 92 or
                row['disk_usage'] > 95 or
                row['network_in'] > 200 or
                row['network_out'] > 200
            )
            # Simple score based on how far from normal
            score = max(
                max(0, (row['cpu_usage'] - 70) / 30),
                max(0, (row['memory_usage'] - 75) / 25),
                max(0, (row['disk_usage'] - 80) / 20),
                max(0, (row['network_in'] - 100) / 100),
                max(0, (row['network_out'] - 100) / 100)
            )
            results.append({
                'is_anomaly': is_anomaly,
                'anomaly_score': round(float(score), 4),
                'index': i
            })
        return results

    def save_model(self):
        """Save trained model to disk."""
        payload = {
            'model': self.model,
            'scaler': self.scaler,
            'sklearn_version': sklearn.__version__,
        }
        try:
            with open(self.model_path, 'wb') as f:
                pickle.dump(payload, f)
            logger.info("Model saved successfully")
        except OSError:
            fallback_path = os.path.join(tempfile.gettempdir(), 'cloudmonitor_trained_model.pkl')
            try:
                with open(fallback_path, 'wb') as f:
                    pickle.dump(payload, f)
                self.model_path = fallback_path
                logger.info("Model saved to temp path %s", fallback_path)
            except Exception as e:
                logger.warning(f"Could not persist trained model: {e}")
        except Exception as e:
            logger.error(f"Error saving model: {e}")

    def load_model(self):
        """Load trained model from disk if compatible with the current scikit-learn version."""
        candidates = [
            self.model_path,
            os.path.join(tempfile.gettempdir(), 'cloudmonitor_trained_model.pkl'),
        ]
        for path in candidates:
            if not os.path.exists(path):
                continue
            try:
                with warnings.catch_warnings(record=True) as caught:
                    warnings.simplefilter('always')
                    with open(path, 'rb') as f:
                        data = pickle.load(f)
                    version_mismatch = any(
                        'InconsistentVersionWarning' in type(w.message).__name__
                        for w in caught
                    )
                saved_ver = data.get('sklearn_version') if isinstance(data, dict) else None
                if version_mismatch or (saved_ver and saved_ver != sklearn.__version__):
                    logger.info(
                        "Skipping incompatible model artifact at %s (saved=%s, current=%s); will retrain.",
                        path,
                        saved_ver,
                        sklearn.__version__,
                    )
                    continue
                self.model = data['model']
                self.scaler = data['scaler']
                self.is_trained = True
                logger.info("Model loaded successfully from %s", path)
                return
            except Exception as e:
                logger.warning(f"Could not load model from {path} ({e}); will retrain if needed.")
