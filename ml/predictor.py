"""Linear-regression resource usage and capacity predictor."""

from datetime import datetime, timedelta, timezone
import logging

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression

logger = logging.getLogger(__name__)

PERCENTAGE_METRICS = {'cpu_usage', 'memory_usage', 'disk_usage'}


class ResourcePredictor:
    """Predicts future cloud resource usage and capacity exhaustion using linear regression."""

    def __init__(self, stable_slope_threshold=0.05):
        """Initialize the predictor.

        Args:
            stable_slope_threshold: Absolute slope (units/hour) below which a
                metric trend is classified as 'stable'.
        """
        self.stable_slope_threshold = stable_slope_threshold

    @staticmethod
    def _parse_timestamp(value):
        """Convert datetime or ISO timestamp string into a UTC-naive datetime."""
        if isinstance(value, datetime):
            return value.replace(tzinfo=None) if value.tzinfo else value
        if isinstance(value, str):
            try:
                parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
                return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed
            except ValueError:
                return None
        return None

    def _prepare_series(self, historical_data, metric_name):
        """Extract sorted elapsed hours (X) and metric values (y) from input data.

        Supports DataFrames, lists of dicts, and SQLAlchemy model sequences.
        Returns (hours_array, values_array, last_timestamp) or (None, None, None).
        """
        if historical_data is None:
            return None, None, None

        if isinstance(historical_data, pd.DataFrame):
            if historical_data.empty or metric_name not in historical_data.columns:
                return None, None, None
            records = historical_data.to_dict(orient='records')
        else:
            records = [
                item if isinstance(item, dict) else {
                    metric_name: getattr(item, metric_name, None),
                    'timestamp': getattr(item, 'timestamp', None),
                }
                for item in historical_data
            ]

        if not records:
            return None, None, None

        rows = []
        for idx, rec in enumerate(records):
            if not isinstance(rec, dict) or metric_name not in rec:
                continue
            val = rec.get(metric_name)
            if val is None:
                continue
            try:
                numeric_val = float(val)
            except (TypeError, ValueError):
                continue
            if np.isnan(numeric_val) or np.isinf(numeric_val):
                continue

            ts = self._parse_timestamp(rec.get('timestamp'))
            rows.append((ts, idx, numeric_val))

        if len(rows) < 2:
            logger.warning(f"Not enough valid data points ({len(rows)}) for '{metric_name}'")
            return None, None, None

        has_timestamps = all(r[0] is not None for r in rows)
        if has_timestamps:
            rows.sort(key=lambda r: r[0])
            start_ts = rows[0][0]
            last_ts = rows[-1][0]
            hours = np.array([(r[0] - start_ts).total_seconds() / 3600.0 for r in rows], dtype=float)
        else:
            # Fall back to uniform 1-hour intervals when timestamps are missing
            last_ts = datetime.now(timezone.utc).replace(tzinfo=None)
            hours = np.array([float(i) for i in range(len(rows))], dtype=float)

        values = np.array([r[2] for r in rows], dtype=float)

        # Guard against identical timestamps collapsing all X values
        if np.allclose(hours, hours[0]):
            hours = np.array([float(i) for i in range(len(rows))], dtype=float)

        return hours, values, last_ts

    def _fit_model(self, hours, values):
        """Fit a LinearRegression model and compute slope and R^2 score."""
        x = hours.reshape(-1, 1)
        model = LinearRegression()
        model.fit(x, values)
        slope = float(model.coef_[0])

        # Handle flat target data where variance is zero
        if np.allclose(values, values[0]):
            r2 = 1.0
        else:
            r2 = float(model.score(x, values))

        return model, slope, r2

    @staticmethod
    def _clamp_value(metric_name, value):
        """Clamp percentage metrics to [0, 100] and other metrics to >= 0."""
        if metric_name in PERCENTAGE_METRICS:
            return float(max(0.0, min(100.0, value)))
        return float(max(0.0, value))

    def get_trend(self, historical_data, metric_name):
        """Return 'increasing', 'decreasing', or 'stable' trend for a metric."""
        hours, values, _ = self._prepare_series(historical_data, metric_name)
        if hours is None:
            return 'stable'

        try:
            _, slope, _ = self._fit_model(hours, values)
            if slope > self.stable_slope_threshold:
                return 'increasing'
            if slope < -self.stable_slope_threshold:
                return 'decreasing'
            return 'stable'
        except Exception as e:
            logger.error(f"Error computing trend for {metric_name}: {e}")
            return 'stable'

    def predict_usage(self, historical_data, metric_name, hours_ahead=24):
        """Predict future resource usage based on historical linear trend."""
        if hours_ahead <= 0:
            logger.warning("hours_ahead must be positive")
            return None

        hours, values, last_ts = self._prepare_series(historical_data, metric_name)
        if hours is None:
            return None

        try:
            model, slope, r2 = self._fit_model(hours, values)
            last_hour = float(hours[-1])
            target_hour = last_hour + float(hours_ahead)
            raw_pred = float(model.predict(np.array([[target_hour]]))[0])
            predicted_value = round(self._clamp_value(metric_name, raw_pred), 2)

            # Build hourly forecast points (cap step count for very large horizons)
            step = max(1, int(np.ceil(hours_ahead / 24)))
            forecast = []
            for h in range(step, int(hours_ahead) + 1, step):
                pt_raw = float(model.predict(np.array([[last_hour + h]]))[0])
                forecast.append({
                    'hours_ahead': h,
                    'timestamp': (last_ts + timedelta(hours=h)).isoformat(),
                    'predicted_value': round(self._clamp_value(metric_name, pt_raw), 2),
                })

            if slope > self.stable_slope_threshold:
                trend = 'increasing'
            elif slope < -self.stable_slope_threshold:
                trend = 'decreasing'
            else:
                trend = 'stable'

            return {
                'metric': metric_name,
                'current_value': round(float(values[-1]), 2),
                'predicted_value': predicted_value,
                'hours_ahead': hours_ahead,
                'slope_per_hour': round(slope, 4),
                'trend': trend,
                'r2_score': round(r2, 4),
                'forecast': forecast,
            }
        except Exception as e:
            logger.error(f"Error predicting usage for {metric_name}: {e}")
            return None

    def predict_capacity(self, historical_data, metric_name, threshold=90):
        """Predict when a resource metric will reach or exceed the given threshold."""
        hours, values, last_ts = self._prepare_series(historical_data, metric_name)
        if hours is None:
            return None

        try:
            model, slope, r2 = self._fit_model(hours, values)
            current_value = float(values[-1])

            if slope > self.stable_slope_threshold:
                trend = 'increasing'
            elif slope < -self.stable_slope_threshold:
                trend = 'decreasing'
            else:
                trend = 'stable'

            if current_value >= threshold:
                return {
                    'metric': metric_name,
                    'current_value': round(current_value, 2),
                    'threshold': threshold,
                    'already_exceeded': True,
                    'will_exceed': True,
                    'hours_until_threshold': 0.0,
                    'estimated_time': last_ts.isoformat(),
                    'slope_per_hour': round(slope, 4),
                    'trend': trend,
                    'r2_score': round(r2, 4),
                    'message': f"{metric_name} has already reached or exceeded threshold {threshold}.",
                }

            # Flat or decreasing trend will not reach a higher threshold
            if slope <= 1e-6:
                return {
                    'metric': metric_name,
                    'current_value': round(current_value, 2),
                    'threshold': threshold,
                    'already_exceeded': False,
                    'will_exceed': False,
                    'hours_until_threshold': None,
                    'estimated_time': None,
                    'slope_per_hour': round(slope, 4),
                    'trend': trend,
                    'r2_score': round(r2, 4),
                    'message': f"{metric_name} trend is {trend}; threshold {threshold} is not projected to be reached.",
                }

            last_hour = float(hours[-1])
            intercept = float(model.intercept_)
            target_hour = (float(threshold) - intercept) / slope
            hours_until = max(0.0, target_hour - last_hour)
            estimated_time = last_ts + timedelta(hours=hours_until)

            return {
                'metric': metric_name,
                'current_value': round(current_value, 2),
                'threshold': threshold,
                'already_exceeded': False,
                'will_exceed': True,
                'hours_until_threshold': round(hours_until, 2),
                'estimated_time': estimated_time.isoformat(),
                'slope_per_hour': round(slope, 4),
                'trend': trend,
                'r2_score': round(r2, 4),
                'message': (
                    f"{metric_name} is projected to reach {threshold} in "
                    f"{round(hours_until, 2)} hours."
                ),
            }
        except Exception as e:
            logger.error(f"Error predicting capacity for {metric_name}: {e}")
            return None
