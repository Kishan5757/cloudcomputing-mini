import random
import math
from datetime import datetime, timedelta


class SimulationService:
    # Server profiles with baseline characteristics
    SERVER_PROFILES = {
        'web-server': {'cpu_base': 35, 'mem_base': 45, 'disk_base': 55, 'net_base': 15},
        'api-server': {'cpu_base': 25, 'mem_base': 40, 'disk_base': 40, 'net_base': 25},
        'db-server': {'cpu_base': 45, 'mem_base': 65, 'disk_base': 70, 'net_base': 10},
        'cache-server': {'cpu_base': 20, 'mem_base': 80, 'disk_base': 30, 'net_base': 20},
        'monitor-server': {'cpu_base': 15, 'mem_base': 30, 'disk_base': 35, 'net_base': 5},
    }

    @staticmethod
    def get_server_profile(server_name):
        for key, profile in SimulationService.SERVER_PROFILES.items():
            if key in server_name:
                return profile
        return {'cpu_base': 30, 'mem_base': 40, 'disk_base': 50, 'net_base': 10}

    @staticmethod
    def generate_metric(server_name, timestamp=None):
        """Generate a single realistic metric reading for a server."""
        profile = SimulationService.get_server_profile(server_name)
        if timestamp is None:
            timestamp = datetime.utcnow()

        # Time-based variation (simulate daily patterns - busier during work hours)
        hour = timestamp.hour
        time_factor = 1.0 + 0.3 * math.sin(math.pi * (hour - 6) / 12) if 6 <= hour <= 18 else 0.7

        # Random variation
        noise = lambda: random.gauss(0, 5)

        # Occasional spike (5% chance)
        spike = random.random() < 0.05
        spike_amount = random.uniform(20, 40) if spike else 0

        cpu = max(0, min(100, profile['cpu_base'] * time_factor + noise() + spike_amount))
        memory = max(0, min(100, profile['mem_base'] * time_factor + noise() + (spike_amount * 0.7)))
        disk = max(0, min(100, profile['disk_base'] + random.gauss(0, 2)))  # Disk changes slowly
        network_in = max(0, profile['net_base'] * time_factor + random.gauss(0, 3) + (spike_amount * 0.5))
        network_out = max(0, profile['net_base'] * time_factor * 0.8 + random.gauss(0, 2) + (spike_amount * 0.3))
        disk_read = max(0, random.gauss(5, 2) + (spike_amount * 0.2))
        disk_write = max(0, random.gauss(3, 1.5) + (spike_amount * 0.15))
        uptime = random.uniform(100, 2000)  # hours

        return {
            'cpu_usage': round(cpu, 2),
            'memory_usage': round(memory, 2),
            'disk_usage': round(disk, 2),
            'network_in': round(network_in, 2),
            'network_out': round(network_out, 2),
            'disk_read': round(disk_read, 2),
            'disk_write': round(disk_write, 2),
            'server_uptime': round(uptime, 2),
            'timestamp': timestamp,
        }

    @staticmethod
    def generate_historical_data(server_name, days=7, interval_minutes=30):
        """Generate historical metrics for a server over specified days."""
        data = []
        end_time = datetime.utcnow()
        start_time = end_time - timedelta(days=days)
        current = start_time
        while current <= end_time:
            metric = SimulationService.generate_metric(server_name, current)
            data.append(metric)
            current += timedelta(minutes=interval_minutes)
        return data
