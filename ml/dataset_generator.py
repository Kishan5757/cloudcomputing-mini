"""Synthetic dataset generator for training and evaluating ML models."""

from datetime import datetime, timedelta, timezone
import logging
import os

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


class DatasetGenerator:
    """Generates synthetic normal and anomalous cloud infrastructure metrics."""

    def __init__(self, random_state=42):
        """Initialize random number generator for reproducible datasets."""
        self.random_state = random_state
        self.rng = np.random.default_rng(random_state)

    def _generate_timestamps(self, num_samples, step_minutes=5):
        """Generate a sequence of ISO timestamps ending at the current UTC time."""
        end_time = datetime.now(timezone.utc).replace(tzinfo=None)
        start_time = end_time - timedelta(minutes=step_minutes * max(0, num_samples - 1))
        return [
            (start_time + timedelta(minutes=step_minutes * i)).isoformat()
            for i in range(num_samples)
        ]

    def generate_normal_data(self, num_samples=1000):
        """Generate normal operating metrics with realistic diurnal patterns."""
        if num_samples <= 0:
            return pd.DataFrame(columns=[
                'timestamp', 'cpu_usage', 'memory_usage', 'disk_usage',
                'network_in', 'network_out', 'is_anomaly',
            ])

        t = np.linspace(0, 4 * np.pi, num_samples)
        diurnal = np.sin(t)

        cpu = np.clip(38.0 + 14.0 * diurnal + self.rng.normal(0, 5.5, num_samples), 5.0, 78.0)
        memory = np.clip(52.0 + 8.0 * diurnal + self.rng.normal(0, 4.0, num_samples), 20.0, 82.0)
        disk = np.clip(45.0 + np.linspace(0, 5.0, num_samples) + self.rng.normal(0, 1.5, num_samples), 15.0, 80.0)
        network_in = np.clip(42.0 + 15.0 * diurnal + self.rng.normal(0, 8.0, num_samples), 2.0, 110.0)
        network_out = np.clip(36.0 + 12.0 * diurnal + self.rng.normal(0, 7.0, num_samples), 2.0, 100.0)

        return pd.DataFrame({
            'timestamp': self._generate_timestamps(num_samples),
            'cpu_usage': np.round(cpu, 2),
            'memory_usage': np.round(memory, 2),
            'disk_usage': np.round(disk, 2),
            'network_in': np.round(network_in, 2),
            'network_out': np.round(network_out, 2),
            'is_anomaly': np.zeros(num_samples, dtype=int),
        })

    def generate_anomaly_data(self, num_samples=100):
        """Generate anomalous metrics including resource spikes, drops, and network floods."""
        if num_samples <= 0:
            return pd.DataFrame(columns=[
                'timestamp', 'cpu_usage', 'memory_usage', 'disk_usage',
                'network_in', 'network_out', 'is_anomaly',
            ])

        # Split anomalies evenly across distinct failure modes
        cpu = np.zeros(num_samples)
        memory = np.zeros(num_samples)
        disk = np.zeros(num_samples)
        network_in = np.zeros(num_samples)
        network_out = np.zeros(num_samples)

        for i in range(num_samples):
            mode = i % 4
            if mode == 0:
                # Compute exhaustion spike (CPU + memory spike)
                cpu[i] = self.rng.uniform(88.0, 99.9)
                memory[i] = self.rng.uniform(85.0, 99.5)
                disk[i] = self.rng.uniform(45.0, 82.0)
                network_in[i] = self.rng.uniform(40.0, 120.0)
                network_out[i] = self.rng.uniform(35.0, 110.0)
            elif mode == 1:
                # Network traffic surge / DDoS or exfiltration
                cpu[i] = self.rng.uniform(60.0, 95.0)
                memory[i] = self.rng.uniform(55.0, 88.0)
                disk[i] = self.rng.uniform(40.0, 75.0)
                network_in[i] = self.rng.uniform(190.0, 450.0)
                network_out[i] = self.rng.uniform(180.0, 420.0)
            elif mode == 2:
                # Disk saturation anomaly
                cpu[i] = self.rng.uniform(40.0, 80.0)
                memory[i] = self.rng.uniform(65.0, 92.0)
                disk[i] = self.rng.uniform(92.0, 99.9)
                network_in[i] = self.rng.uniform(20.0, 90.0)
                network_out[i] = self.rng.uniform(20.0, 85.0)
            else:
                # Sudden service drop / crash (near-zero activity)
                cpu[i] = self.rng.uniform(0.0, 2.5)
                memory[i] = self.rng.uniform(1.0, 8.0)
                disk[i] = self.rng.uniform(40.0, 70.0)
                network_in[i] = self.rng.uniform(0.0, 1.0)
                network_out[i] = self.rng.uniform(0.0, 1.0)

        return pd.DataFrame({
            'timestamp': self._generate_timestamps(num_samples),
            'cpu_usage': np.round(cpu, 2),
            'memory_usage': np.round(memory, 2),
            'disk_usage': np.round(disk, 2),
            'network_in': np.round(network_in, 2),
            'network_out': np.round(network_out, 2),
            'is_anomaly': np.ones(num_samples, dtype=int),
        })

    def generate_mixed_dataset(self, normal_ratio=0.95, num_samples=1000):
        """Combine normal and anomaly data with labels into a shuffled DataFrame."""
        normal_ratio = float(np.clip(normal_ratio, 0.0, 1.0))
        num_normal = int(round(num_samples * normal_ratio))
        num_anomaly = max(0, num_samples - num_normal)

        normal_df = self.generate_normal_data(num_samples=num_normal)
        anomaly_df = self.generate_anomaly_data(num_samples=num_anomaly)

        combined = pd.concat([normal_df, anomaly_df], ignore_index=True)
        shuffled = combined.sample(frac=1.0, random_state=self.random_state).reset_index(drop=True)
        return shuffled

    def save_to_csv(self, data, filename):
        """Save dataset (DataFrame or list of dicts) to a CSV file."""
        try:
            df = data if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
            parent = os.path.dirname(os.path.abspath(filename))
            if parent and not os.path.exists(parent):
                os.makedirs(parent, exist_ok=True)
            df.to_csv(filename, index=False)
            logger.info(f"Saved {len(df)} records to {filename}")
            return True
        except Exception as e:
            logger.error(f"Error saving dataset to {filename}: {e}")
            return False

    def load_from_csv(self, filename):
        """Load dataset from a CSV file into a DataFrame."""
        try:
            if not os.path.exists(filename):
                logger.warning(f"Dataset file not found: {filename}")
                return None
            df = pd.read_csv(filename)
            logger.info(f"Loaded {len(df)} records from {filename}")
            return df
        except Exception as e:
            logger.error(f"Error loading dataset from {filename}: {e}")
            return None
