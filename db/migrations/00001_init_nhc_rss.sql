-- First migration (2023-09-04, was sql/migrations/2023-09-04_init_nhc_rss_table.sql). Kept idempotent:
-- goose's database on the old Nomad host was made by that file without a version table.

-- +goose Up
CREATE SCHEMA IF NOT EXISTS odin;
CREATE TABLE IF NOT EXISTS odin.nhc_rss (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    storm_id TEXT NOT NULL,
    adv_num INTEGER NOT NULL,
    parsed JSONB NOT NULL,
    processed BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_odin_unique_storm ON odin.nhc_rss (storm_id, adv_num);

-- +goose Down
DROP TABLE IF EXISTS odin.nhc_rss;
DROP SCHEMA IF EXISTS odin;
