CREATE DATABASE IF NOT EXISTS powersaver_ai
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE powersaver_ai;

CREATE TABLE IF NOT EXISTS users (
  id INT AUTO_INCREMENT PRIMARY KEY,
  name VARCHAR(120) NOT NULL,
  email VARCHAR(160) NOT NULL UNIQUE,
  password_hash VARCHAR(255) NOT NULL,
  role ENUM('user','admin') NOT NULL DEFAULT 'user',
  is_active TINYINT(1) NOT NULL DEFAULT 1,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  last_login TIMESTAMP NULL,
  INDEX idx_users_email (email),
  INDEX idx_users_role (role)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS electricity_bills (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NOT NULL,
  billing_month TINYINT NOT NULL,
  billing_year SMALLINT NOT NULL,
  units_kwh DECIMAL(10,2) NOT NULL,
  amount_rs DECIMAL(10,2) NOT NULL,
  tariff_rate DECIMAL(8,2) DEFAULT NULL,
  source ENUM('manual','ocr') DEFAULT 'manual',
  document_id INT NULL,
  notes VARCHAR(255) NULL,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_user_bill (user_id, billing_month, billing_year),
  CONSTRAINT fk_bills_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  INDEX idx_bills_user (user_id),
  INDEX idx_bills_year_month (billing_year, billing_month)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS appliances (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NOT NULL,
  name VARCHAR(120) NOT NULL,
  category VARCHAR(80) NOT NULL,
  wattage DECIMAL(10,2) NOT NULL,
  quantity INT NOT NULL DEFAULT 1,
  daily_hours DECIMAL(5,2) NOT NULL DEFAULT 1,
  monthly_days INT NOT NULL DEFAULT 30,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_appl_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  INDEX idx_appl_user (user_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS appliance_usage (
  id INT AUTO_INCREMENT PRIMARY KEY,
  appliance_id INT NOT NULL,
  user_id INT NOT NULL,
  usage_month TINYINT NOT NULL,
  usage_year SMALLINT NOT NULL,
  estimated_kwh DECIMAL(10,2) NOT NULL,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_usage_appl FOREIGN KEY (appliance_id) REFERENCES appliances(id) ON DELETE CASCADE,
  CONSTRAINT fk_usage_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  INDEX idx_usage_user (user_id),
  INDEX idx_usage_period (usage_year, usage_month)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS tariff_settings (
  id INT AUTO_INCREMENT PRIMARY KEY,
  slab_name VARCHAR(80) NOT NULL,
  min_units DECIMAL(10,2) NOT NULL,
  max_units DECIMAL(10,2) NOT NULL,
  rate_per_unit DECIMAL(8,2) NOT NULL,
  fixed_charge DECIMAL(8,2) DEFAULT 0,
  is_active TINYINT(1) DEFAULT 1
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS predictions (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NOT NULL,
  target_month TINYINT NOT NULL,
  target_year SMALLINT NOT NULL,
  predicted_units DECIMAL(10,2) NOT NULL,
  predicted_amount DECIMAL(10,2) NOT NULL,
  model_version_id INT NULL,
  confidence_note VARCHAR(255) NULL,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_pred_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  INDEX idx_pred_user (user_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS recommendations (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NOT NULL,
  appliance_id INT NULL,
  title VARCHAR(160) NOT NULL,
  description TEXT NOT NULL,
  estimated_saving_kwh DECIMAL(10,2) DEFAULT 0,
  estimated_saving_rs DECIMAL(10,2) DEFAULT 0,
  priority ENUM('low','medium','high') DEFAULT 'medium',
  is_dismissed TINYINT(1) DEFAULT 0,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_rec_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  INDEX idx_rec_user (user_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS notifications (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NOT NULL,
  title VARCHAR(160) NOT NULL,
  message TEXT NOT NULL,
  type VARCHAR(40) DEFAULT 'info',
  is_read TINYINT(1) DEFAULT 0,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_notif_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  INDEX idx_notif_user (user_id, is_read)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS uploaded_documents (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NOT NULL,
  filename VARCHAR(255) NOT NULL,
  original_name VARCHAR(255) NOT NULL,
  mime_type VARCHAR(80) NULL,
  extracted_json TEXT NULL,
  uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_doc_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS user_preferences (
  user_id INT PRIMARY KEY,
  currency VARCHAR(8) DEFAULT 'INR',
  alert_high_usage TINYINT(1) DEFAULT 1,
  alert_bill_reminder TINYINT(1) DEFAULT 1,
  carbon_factor DECIMAL(6,4) DEFAULT 0.8200,
  CONSTRAINT fk_pref_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS model_versions (
  id INT AUTO_INCREMENT PRIMARY KEY,
  model_name VARCHAR(80) NOT NULL,
  algorithm VARCHAR(80) NOT NULL,
  mae DECIMAL(10,4) NULL,
  rmse DECIMAL(10,4) NULL,
  r2 DECIMAL(10,4) NULL,
  dataset_rows INT NULL,
  model_path VARCHAR(255) NULL,
  is_active TINYINT(1) DEFAULT 0,
  trained_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS activity_logs (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NULL,
  action VARCHAR(120) NOT NULL,
  details VARCHAR(500) NULL,
  ip_address VARCHAR(64) NULL,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_logs_user (user_id),
  INDEX idx_logs_time (created_at)
) ENGINE=InnoDB;

-- Seed tariff slabs (typical Indian domestic slabs)
INSERT INTO tariff_settings (slab_name, min_units, max_units, rate_per_unit, fixed_charge) VALUES
('Slab 1', 0, 100, 4.50, 50),
('Slab 2', 101, 200, 6.50, 50),
('Slab 3', 201, 500, 8.00, 50),
('Slab 4', 501, 999999, 9.50, 50)
ON DUPLICATE KEY UPDATE slab_name = slab_name;

-- Seed admin account (password: Admin@123) -- change immediately after first login
INSERT INTO users (name, email, password_hash, role)
VALUES ('Administrator', 'admin@powersaver.ai',
        'scrypt:32768:8:1$PLACEHOLDER$change-me-on-first-run', 'admin')
ON DUPLICATE KEY UPDATE email = email;