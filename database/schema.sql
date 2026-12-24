-- CloudMonitor MySQL Database Schema

CREATE DATABASE IF NOT EXISTS cloud_monitor
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE cloud_monitor;

-- Drop existing tables in reverse dependency order for FK constraints
DROP TABLE IF EXISTS monitoring_reports;
DROP TABLE IF EXISTS alerts;
DROP TABLE IF EXISTS alert_thresholds;
DROP TABLE IF EXISTS resource_metrics;
DROP TABLE IF EXISTS cloud_servers;
DROP TABLE IF EXISTS users;

-- Users table
CREATE TABLE users (
    id INT AUTO_INCREMENT PRIMARY KEY,
    username VARCHAR(80) UNIQUE NOT NULL,
    email VARCHAR(120) UNIQUE NOT NULL,
    password_hash VARCHAR(256) NOT NULL,
    role VARCHAR(20) DEFAULT 'user',
    is_active BOOLEAN DEFAULT TRUE,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    last_login DATETIME
) ENGINE=InnoDB;

-- Cloud servers inventory table
CREATE TABLE cloud_servers (
    id INT AUTO_INCREMENT PRIMARY KEY,
    server_name VARCHAR(100) NOT NULL,
    ip_address VARCHAR(45),
    instance_id VARCHAR(50),
    server_type VARCHAR(50),
    region VARCHAR(50) DEFAULT 'us-east-1',
    status VARCHAR(20) DEFAULT 'running',
    os_type VARCHAR(50) DEFAULT 'Linux',
    added_by INT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (added_by) REFERENCES users(id)
) ENGINE=InnoDB;

-- Resource metrics time-series table
CREATE TABLE resource_metrics (
    id INT AUTO_INCREMENT PRIMARY KEY,
    server_id INT NOT NULL,
    cpu_usage FLOAT,
    memory_usage FLOAT,
    disk_usage FLOAT,
    network_in FLOAT,
    network_out FLOAT,
    disk_read FLOAT,
    disk_write FLOAT,
    server_uptime FLOAT,
    is_anomaly BOOLEAN DEFAULT FALSE,
    anomaly_score FLOAT,
    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (server_id) REFERENCES cloud_servers(id),
    INDEX idx_timestamp (timestamp),
    INDEX idx_server_time (server_id, timestamp)
) ENGINE=InnoDB;

-- Alert thresholds configuration table
CREATE TABLE alert_thresholds (
    id INT AUTO_INCREMENT PRIMARY KEY,
    metric_name VARCHAR(50) NOT NULL,
    warning_threshold FLOAT NOT NULL,
    critical_threshold FLOAT NOT NULL,
    is_active BOOLEAN DEFAULT TRUE,
    created_by INT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (created_by) REFERENCES users(id)
) ENGINE=InnoDB;

-- Alerts history table
CREATE TABLE alerts (
    id INT AUTO_INCREMENT PRIMARY KEY,
    server_id INT NOT NULL,
    metric_name VARCHAR(50) NOT NULL,
    metric_value FLOAT NOT NULL,
    threshold_value FLOAT NOT NULL,
    severity VARCHAR(20) NOT NULL,
    message TEXT NOT NULL,
    is_resolved BOOLEAN DEFAULT FALSE,
    is_notified BOOLEAN DEFAULT FALSE,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    resolved_at DATETIME,
    FOREIGN KEY (server_id) REFERENCES cloud_servers(id),
    INDEX idx_severity (severity),
    INDEX idx_created (created_at)
) ENGINE=InnoDB;

-- Monitoring reports table
CREATE TABLE monitoring_reports (
    id INT AUTO_INCREMENT PRIMARY KEY,
    report_name VARCHAR(200) NOT NULL,
    report_type VARCHAR(50) NOT NULL,
    start_date DATETIME NOT NULL,
    end_date DATETIME NOT NULL,
    file_path VARCHAR(500),
    generated_by INT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (generated_by) REFERENCES users(id)
) ENGINE=InnoDB;
