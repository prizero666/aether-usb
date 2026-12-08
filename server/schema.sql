-- PRIZERO / Aether intake table.
-- Run this once in phpMyAdmin or the store database.
-- It does not touch any existing store table.

CREATE TABLE IF NOT EXISTS `aether_intakes` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `report_id` VARCHAR(80) NOT NULL,
  `serial` VARCHAR(160) DEFAULT NULL,
  `brand` VARCHAR(120) DEFAULT NULL,
  `model` VARCHAR(220) DEFAULT NULL,
  `grade` VARCHAR(4) DEFAULT NULL,
  `score` SMALLINT DEFAULT NULL,
  `verdict` VARCHAR(80) DEFAULT NULL,
  `technician` VARCHAR(120) DEFAULT NULL,
  `payload` LONGTEXT NOT NULL,
  `created_at` DATETIME NOT NULL,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uniq_report_id` (`report_id`),
  KEY `idx_serial` (`serial`),
  KEY `idx_created` (`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
