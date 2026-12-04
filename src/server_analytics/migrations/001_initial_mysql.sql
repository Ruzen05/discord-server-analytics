-- 001_initial_mysql.sql
-- Initial MySQL 8.x schema for discord-server-analytics
-- Stores privacy-preserving server activity metadata (no raw message contents).

CREATE TABLE IF NOT EXISTS schema_migrations (
    version VARCHAR(64) NOT NULL,
    applied_at DATETIME(6) NOT NULL,
    PRIMARY KEY (version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS guild_registry (
    guild_id BIGINT UNSIGNED NOT NULL,
    guild_name VARCHAR(128) NOT NULL,
    member_count INT UNSIGNED NOT NULL DEFAULT 0,
    updated_at DATETIME(6) NOT NULL,
    PRIMARY KEY (guild_id),
    KEY idx_guild_registry_updated (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS message_events (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    guild_id BIGINT UNSIGNED NOT NULL,
    channel_id BIGINT UNSIGNED NOT NULL,
    channel_name VARCHAR(128) NOT NULL,
    user_id BIGINT UNSIGNED NOT NULL,
    username VARCHAR(64) NOT NULL,
    word_count INT UNSIGNED NOT NULL DEFAULT 0,
    attachment_count SMALLINT UNSIGNED NOT NULL DEFAULT 0,
    created_at DATETIME(6) NOT NULL,
    PRIMARY KEY (id),
    KEY idx_msg_guild_created (guild_id, created_at),
    KEY idx_msg_guild_channel_created (guild_id, channel_id, created_at),
    KEY idx_msg_guild_user_created (guild_id, user_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS member_events (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    guild_id BIGINT UNSIGNED NOT NULL,
    user_id BIGINT UNSIGNED NOT NULL,
    event_type ENUM('join', 'leave') NOT NULL,
    created_at DATETIME(6) NOT NULL,
    PRIMARY KEY (id),
    KEY idx_member_guild_created (guild_id, created_at),
    KEY idx_member_guild_type_created (guild_id, event_type, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS voice_sessions (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    guild_id BIGINT UNSIGNED NOT NULL,
    channel_id BIGINT UNSIGNED NOT NULL,
    user_id BIGINT UNSIGNED NOT NULL,
    joined_at DATETIME(6) NOT NULL,
    left_at DATETIME(6) NOT NULL,
    duration_seconds INT UNSIGNED NOT NULL DEFAULT 0,
    PRIMARY KEY (id),
    KEY idx_voice_guild_joined (guild_id, joined_at),
    KEY idx_voice_guild_user_joined (guild_id, user_id, joined_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
