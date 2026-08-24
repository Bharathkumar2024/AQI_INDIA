-- ============================================================
-- INDIA AQI INTELLIGENCE — SUPABASE MIGRATION
-- Run this in your Supabase SQL editor:
-- https://supabase.com/dashboard/project/_/sql
-- ============================================================

-- ------------------------------------------------------------
-- 1. aqi_history — consolidated flat table for fast queries
-- ------------------------------------------------------------

CREATE TABLE IF NOT EXISTS aqi_history (
    id              BIGSERIAL PRIMARY KEY,
    location_id     UUID REFERENCES locations(id) ON DELETE SET NULL,
    location_name   TEXT,
    state_name      TEXT,
    district_name   TEXT,
    latitude        DOUBLE PRECISION NOT NULL,
    longitude       DOUBLE PRECISION NOT NULL,
    timestamp       TIMESTAMPTZ NOT NULL,
    aqi             DOUBLE PRECISION,
    aqi_category    TEXT,
    pm25            DOUBLE PRECISION,
    pm10            DOUBLE PRECISION,
    no2             DOUBLE PRECISION,
    so2             DOUBLE PRECISION,
    co              DOUBLE PRECISION,
    o3              DOUBLE PRECISION,
    dust            DOUBLE PRECISION,
    data_source     TEXT DEFAULT 'open-meteo',
    prediction_type TEXT DEFAULT 'predicted',
    model_name      TEXT DEFAULT 'XGBoost',
    model_version   TEXT DEFAULT '1.0',
    processing_timestamp TIMESTAMPTZ DEFAULT NOW(),
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT uq_aqi_history
        UNIQUE (location_id, timestamp, data_source, model_version)
);

-- ------------------------------------------------------------
-- 2. Performance indexes
-- ------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_aqi_history_location_time
    ON aqi_history (location_id, timestamp DESC);

CREATE INDEX IF NOT EXISTS idx_aqi_history_timestamp
    ON aqi_history (timestamp DESC);

CREATE INDEX IF NOT EXISTS idx_aqi_history_state_time
    ON aqi_history (state_name, timestamp DESC);

CREATE INDEX IF NOT EXISTS idx_aqi_history_coords
    ON aqi_history (latitude, longitude);

CREATE INDEX IF NOT EXISTS idx_aqi_history_location_name
    ON aqi_history (LOWER(location_name));

-- ------------------------------------------------------------
-- 3. Ensure locations table has needed columns
-- ------------------------------------------------------------

ALTER TABLE locations ADD COLUMN IF NOT EXISTS name TEXT;
ALTER TABLE locations ADD COLUMN IF NOT EXISTS state TEXT;
ALTER TABLE locations ADD COLUMN IF NOT EXISTS district TEXT;
ALTER TABLE locations ADD COLUMN IF NOT EXISTS location_type TEXT DEFAULT 'grid';
ALTER TABLE locations ADD COLUMN IF NOT EXISTS active BOOLEAN DEFAULT TRUE;

CREATE INDEX IF NOT EXISTS idx_locations_name
    ON locations (LOWER(name));
CREATE INDEX IF NOT EXISTS idx_locations_state
    ON locations (LOWER(state));

-- ------------------------------------------------------------
-- 4. Latest AQI view (for India-wide overview)
-- ------------------------------------------------------------

CREATE OR REPLACE VIEW aqi_latest AS
SELECT DISTINCT ON (location_id)
    location_id,
    location_name,
    state_name,
    latitude,
    longitude,
    timestamp,
    aqi,
    aqi_category,
    pm25,
    pm10,
    no2,
    so2,
    co,
    o3,
    prediction_type,
    model_version,
    processing_timestamp
FROM aqi_history
WHERE timestamp > NOW() - INTERVAL '6 hours'
ORDER BY location_id, timestamp DESC;

-- ------------------------------------------------------------
-- 5. RLS policy (service role gets full access)
-- ------------------------------------------------------------

ALTER TABLE aqi_history ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "service_role_all" ON aqi_history;
CREATE POLICY "service_role_all" ON aqi_history
    FOR ALL
    USING (auth.role() = 'service_role')
    WITH CHECK (auth.role() = 'service_role');

-- ============================================================
-- DONE. After running this, restart your FastAPI backend.
-- ============================================================
