# MySQL 8 Schema & Indexing Reference

`discord-server-analytics` uses MySQL 8 (`InnoDB`, `utf8mb4_unicode_ci`) as its primary production datastore. On startup, `MySQLAnalyticsStore.run_migrations()` executes pending scripts from `src/server_analytics/migrations/` in lexicographical order and records them in `schema_migrations`.

## Entity-Relationship Diagram

```mermaid
erDiagram
    schema_migrations {
        varchar version PK
        datetime applied_at
    }

    guild_registry {
        bigint_unsigned guild_id PK
        varchar guild_name
        int_unsigned member_count
        datetime updated_at
    }

    message_events {
        bigint_unsigned id PK
        bigint_unsigned guild_id
        bigint_unsigned channel_id
        varchar channel_name
        bigint_unsigned user_id
        varchar username
        int_unsigned word_count
        smallint_unsigned attachment_count
        datetime created_at
    }

    member_events {
        bigint_unsigned id PK
        bigint_unsigned guild_id
        bigint_unsigned user_id
        enum event_type
        datetime created_at
    }

    voice_sessions {
        bigint_unsigned id PK
        bigint_unsigned guild_id
        bigint_unsigned channel_id
        bigint_unsigned user_id
        datetime joined_at
        datetime left_at
        int_unsigned duration_seconds
    }

    guild_registry ||--o{ message_events : "tracks"
    guild_registry ||--o{ member_events : "tracks"
    guild_registry ||--o{ voice_sessions : "tracks"
```

## Table Design & Composite Indexes

| Table | Purpose | Key Indexes |
| --- | --- | --- |
| `schema_migrations` | Idempotent SQL migration ledger | `PRIMARY KEY (version)` |
| `guild_registry` | Latest guild name and member count | `PRIMARY KEY (guild_id)`, `idx_guild_registry_updated (updated_at)` |
| `message_events` | Privacy-safe message metadata (no message body) | `idx_msg_guild_created (guild_id, created_at)`, `idx_msg_guild_channel_created (guild_id, channel_id, created_at)`, `idx_msg_guild_user_created (guild_id, user_id, created_at)` |
| `member_events` | Member `join` / `leave` stream | `idx_member_guild_created (guild_id, created_at)`, `idx_member_guild_type_created (guild_id, event_type, created_at)` |
| `voice_sessions` | Completed voice sessions with duration | `idx_voice_guild_joined (guild_id, joined_at)`, `idx_voice_guild_user_joined (guild_id, user_id, joined_at)` |

## Query & Performance Notes

1. **Snowflake IDs:** Discord 64-bit snowflake IDs are stored in `BIGINT UNSIGNED` columns (`guild_id`, `channel_id`, `user_id`). JSON API responses serialize these IDs as strings to avoid IEEE-754 precision loss in JavaScript browsers.
2. **UTC `DATETIME(6)`:** All timestamps are normalized to UTC before insertion so `DATE(created_at)`, `HOUR(created_at)`, and `WEEKDAY(created_at)` execute consistently without timezone drift.
3. **Range-Leading Composite Indexes:** Every analytics query filters by `guild_id = %s AND created_at >= %s AND created_at <= %s`, aligning directly with the leftmost prefix of the `(guild_id, created_at)` and `(guild_id, ..., created_at)` indexes.
4. **7x24 Heatmap Alignment:** MySQL `WEEKDAY(created_at)` returns `0 = Monday .. 6 = Sunday`, matching Python's `datetime.weekday()` convention.
