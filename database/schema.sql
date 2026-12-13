-- =====================================================================
--  Email Automation System - MySQL schema
--  Compatible with MySQL 8.x and MariaDB 10.5+
--
--  The application creates the database and applies this file
--  automatically on first start. You can also import it manually:
--      mysql -u root -p < database/schema.sql
-- =====================================================================

CREATE DATABASE IF NOT EXISTS email_automation
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE email_automation;

-- ---------------------------------------------------------------------
-- Admin users
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
  id             INT UNSIGNED NOT NULL AUTO_INCREMENT,
  name           VARCHAR(120) NOT NULL,
  email          VARCHAR(255) NOT NULL,
  password_hash  VARCHAR(255) NOT NULL,
  last_login_at  DATETIME NULL,
  created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_users_email (email)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- Contact groups (lists)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS contact_groups (
  id           INT UNSIGNED NOT NULL AUTO_INCREMENT,
  name         VARCHAR(150) NOT NULL,
  description  VARCHAR(500) NULL,
  created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_groups_name (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- Contacts. One row per unique e-mail address (global suppression).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS contacts (
  id               INT UNSIGNED NOT NULL AUTO_INCREMENT,
  email            VARCHAR(255) NOT NULL,
  name             VARCHAR(255) NULL,
  first_name       VARCHAR(120) NULL,
  last_name        VARCHAR(120) NULL,
  company          VARCHAR(255) NULL,
  custom_fields    TEXT NULL,               -- JSON object of extra columns from imports
  status           ENUM('active','unsubscribed','bounced') NOT NULL DEFAULT 'active',
  source           VARCHAR(255) NULL,
  unsubscribed_at  DATETIME NULL,
  bounced_at       DATETIME NULL,
  created_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_contacts_email (email),
  KEY idx_contacts_status (status),
  KEY idx_contacts_name (name),
  KEY idx_contacts_company (company)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Many-to-many: contacts <-> groups
CREATE TABLE IF NOT EXISTS contact_group_members (
  group_id    INT UNSIGNED NOT NULL,
  contact_id  INT UNSIGNED NOT NULL,
  added_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (group_id, contact_id),
  KEY idx_cgm_contact (contact_id),
  CONSTRAINT fk_cgm_group   FOREIGN KEY (group_id)   REFERENCES contact_groups(id) ON DELETE CASCADE,
  CONSTRAINT fk_cgm_contact FOREIGN KEY (contact_id) REFERENCES contacts(id)       ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- Sending accounts (SMTP or Gmail API). Secrets are stored encrypted
-- (Fernet) or read from .env when credential_source = 'env'.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS smtp_accounts (
  id                     INT UNSIGNED NOT NULL AUTO_INCREMENT,
  name                   VARCHAR(150) NOT NULL,
  provider               ENUM('smtp','gmail_api') NOT NULL DEFAULT 'smtp',
  credential_source      ENUM('db','env') NOT NULL DEFAULT 'db',
  from_name              VARCHAR(150) NULL,
  from_email             VARCHAR(255) NOT NULL,
  reply_to               VARCHAR(255) NULL,
  host                   VARCHAR(255) NULL,
  port                   SMALLINT UNSIGNED NULL,
  username               VARCHAR(255) NULL,
  password_encrypted     TEXT NULL,
  security               ENUM('starttls','ssl','none') NOT NULL DEFAULT 'starttls',
  oauth_token_encrypted  TEXT NULL,
  daily_limit            INT UNSIGNED NOT NULL DEFAULT 400,
  is_default             TINYINT(1) NOT NULL DEFAULT 0,
  is_active              TINYINT(1) NOT NULL DEFAULT 1,
  last_sent_at           DATETIME NULL,
  last_error             VARCHAR(1000) NULL,
  last_verified_at       DATETIME NULL,
  created_at             DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at             DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_accounts_active (is_active, is_default)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- Reusable email templates
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS email_templates (
  id          INT UNSIGNED NOT NULL AUTO_INCREMENT,
  name        VARCHAR(150) NOT NULL,
  subject     VARCHAR(500) NOT NULL DEFAULT '',
  body_html   MEDIUMTEXT NULL,
  body_text   MEDIUMTEXT NULL,
  created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_templates_name (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- Campaigns
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS campaigns (
  id                   INT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id              INT UNSIGNED NULL,
  template_id          INT UNSIGNED NULL,
  smtp_account_id      INT UNSIGNED NULL,
  name                 VARCHAR(200) NOT NULL,
  subject              VARCHAR(500) NOT NULL DEFAULT '',
  body_html            MEDIUMTEXT NULL,
  body_text            MEDIUMTEXT NULL,
  include_unsubscribe  TINYINT(1) NOT NULL DEFAULT 1,
  status               ENUM('draft','running','paused','stopped','completed') NOT NULL DEFAULT 'draft',
  pause_reason         VARCHAR(1000) NULL,
  batch_counter        INT UNSIGNED NOT NULL DEFAULT 0,
  batch_pause_until    DATETIME NULL,
  started_at           DATETIME NULL,
  completed_at         DATETIME NULL,
  created_at           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_campaigns_status (status),
  CONSTRAINT fk_campaign_user     FOREIGN KEY (user_id)         REFERENCES users(id)           ON DELETE SET NULL,
  CONSTRAINT fk_campaign_template FOREIGN KEY (template_id)     REFERENCES email_templates(id) ON DELETE SET NULL,
  CONSTRAINT fk_campaign_account  FOREIGN KEY (smtp_account_id) REFERENCES smtp_accounts(id)   ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Campaign-specific recipient list
CREATE TABLE IF NOT EXISTS campaign_contacts (
  id           INT UNSIGNED NOT NULL AUTO_INCREMENT,
  campaign_id  INT UNSIGNED NOT NULL,
  contact_id   INT UNSIGNED NOT NULL,
  added_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_campaign_contact (campaign_id, contact_id),
  KEY idx_cc_contact (contact_id),
  CONSTRAINT fk_cc_campaign FOREIGN KEY (campaign_id) REFERENCES campaigns(id) ON DELETE CASCADE,
  CONSTRAINT fk_cc_contact  FOREIGN KEY (contact_id)  REFERENCES contacts(id)  ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- Persistent sending queue. UNIQUE keys guarantee one message per
-- recipient per campaign, and the queue survives restarts.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS email_queue (
  id               BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  campaign_id      INT UNSIGNED NOT NULL,
  contact_id       INT UNSIGNED NOT NULL,
  email            VARCHAR(255) NOT NULL,
  status           ENUM('pending','sending','sent','failed','cancelled','suppressed') NOT NULL DEFAULT 'pending',
  retry_count      INT UNSIGNED NOT NULL DEFAULT 0,
  next_attempt_at  DATETIME NULL,
  locked_at        DATETIME NULL,
  sent_at          DATETIME NULL,
  last_error       VARCHAR(1000) NULL,
  message_id       VARCHAR(255) NULL,
  created_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_queue_campaign_contact (campaign_id, contact_id),
  UNIQUE KEY uq_queue_campaign_email (campaign_id, email),
  KEY idx_queue_pick (campaign_id, status, next_attempt_at),
  KEY idx_queue_status (status),
  KEY idx_queue_contact (contact_id),
  CONSTRAINT fk_queue_campaign FOREIGN KEY (campaign_id) REFERENCES campaigns(id) ON DELETE CASCADE,
  CONSTRAINT fk_queue_contact  FOREIGN KEY (contact_id)  REFERENCES contacts(id)  ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- Sending history (one row per attempt). Kept even if the campaign or
-- contact is deleted - names are denormalised for that reason.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS email_logs (
  id               BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  campaign_id      INT UNSIGNED NULL,
  queue_id         BIGINT UNSIGNED NULL,
  contact_id       INT UNSIGNED NULL,
  smtp_account_id  INT UNSIGNED NULL,
  recipient_email  VARCHAR(255) NOT NULL,
  campaign_name    VARCHAR(200) NULL,
  subject          VARCHAR(500) NULL,
  status           ENUM('sent','failed','retry','test') NOT NULL,
  error_message    VARCHAR(1000) NULL,
  retry_count      INT UNSIGNED NOT NULL DEFAULT 0,
  created_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_logs_created (created_at),
  KEY idx_logs_status (status, created_at),
  KEY idx_logs_campaign_recipient (campaign_id, recipient_email),
  KEY idx_logs_account_day (smtp_account_id, status, created_at),
  KEY idx_logs_recipient (recipient_email),
  CONSTRAINT fk_logs_campaign FOREIGN KEY (campaign_id)     REFERENCES campaigns(id)     ON DELETE SET NULL,
  CONSTRAINT fk_logs_queue    FOREIGN KEY (queue_id)        REFERENCES email_queue(id)   ON DELETE SET NULL,
  CONSTRAINT fk_logs_contact  FOREIGN KEY (contact_id)      REFERENCES contacts(id)      ON DELETE SET NULL,
  CONSTRAINT fk_logs_account  FOREIGN KEY (smtp_account_id) REFERENCES smtp_accounts(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- Global automation settings (single row, id = 1)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS automation_settings (
  id                   TINYINT UNSIGNED NOT NULL,
  interval_seconds     INT UNSIGNED NOT NULL DEFAULT 30,
  max_per_day          INT UNSIGNED NOT NULL DEFAULT 300,
  batch_size           INT UNSIGNED NOT NULL DEFAULT 50,
  batch_pause_seconds  INT UNSIGNED NOT NULL DEFAULT 300,
  max_retries          INT UNSIGNED NOT NULL DEFAULT 3,
  retry_delay_seconds  INT UNSIGNED NOT NULL DEFAULT 300,
  schedule_enabled     TINYINT(1) NOT NULL DEFAULT 0,
  schedule_start       CHAR(5) NOT NULL DEFAULT '09:00',
  schedule_end         CHAR(5) NOT NULL DEFAULT '18:00',
  schedule_days        VARCHAR(20) NOT NULL DEFAULT '1,2,3,4,5',
  updated_at           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

INSERT IGNORE INTO automation_settings (id) VALUES (1);
