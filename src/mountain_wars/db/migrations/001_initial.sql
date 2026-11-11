-- Initial schema for Mountain Wars core persistence (M2)
-- Idempotent: safe to run multiple times.

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS worlds (
    match_id UUID PRIMARY KEY,
    seed BIGINT NOT NULL,
    radius INT NOT NULL,
    water_ratio DOUBLE PRECISION NOT NULL,
    player_count INT NOT NULL,
    definition JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS matches (
    match_id UUID PRIMARY KEY,
    state TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'domination',
    player_count INT NOT NULL,
    turn_length_seconds INT NOT NULL DEFAULT 30,
    starting_troops_per_player INT NOT NULL DEFAULT 3,
    turn_number INT NOT NULL DEFAULT 0,
    initial_seed BIGINT,
    last_turn_seed BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at TIMESTAMPTZ,
    ended_at TIMESTAMPTZ,
    result TEXT,
    winner_slot INT
);

-- Static terrain/definition hexes per match (bulk loaded at start)
CREATE TABLE IF NOT EXISTS match_hex_terrain (
    match_id UUID NOT NULL,
    q INT NOT NULL,
    r INT NOT NULL,
    terrain TEXT NOT NULL,
    is_ford BOOLEAN NOT NULL DEFAULT FALSE,
    base_capital_slot INT NULL,
    PRIMARY KEY (match_id, q, r)
);
CREATE INDEX IF NOT EXISTS idx_match_hex_terrain_match_q_r
    ON match_hex_terrain (match_id, q, r);

-- Dynamic per-hex state (current materialized state, match-scoped)
CREATE TABLE IF NOT EXISTS hex_state (
    match_id UUID NOT NULL,
    q INT NOT NULL,
    r INT NOT NULL,
    owner_slot INT NULL,
    troop_count INT NOT NULL DEFAULT 0,
    updated_turn INT NOT NULL DEFAULT 0,
    PRIMARY KEY (match_id, q, r)
);
CREATE INDEX IF NOT EXISTS idx_hex_state_match_q_r ON hex_state (match_id, q, r);
CREATE INDEX IF NOT EXISTS idx_hex_state_match_owner ON hex_state (match_id, owner_slot);

-- Owned-hex counters per player slot (transactional, income source of truth)
CREATE TABLE IF NOT EXISTS owned_hex_counters (
    match_id UUID NOT NULL,
    slot INT NOT NULL,
    owned_hexes INT NOT NULL DEFAULT 0,
    PRIMARY KEY (match_id, slot)
);

-- Troops (stable match-scoped troop_id)
CREATE TABLE IF NOT EXISTS troops (
    match_id UUID NOT NULL,
    troop_id TEXT NOT NULL,
    slot INT NOT NULL,
    q INT NOT NULL,
    r INT NOT NULL,
    alive BOOLEAN NOT NULL DEFAULT TRUE,
    spawned_turn INT NOT NULL DEFAULT 0,
    PRIMARY KEY (match_id, troop_id)
);
CREATE INDEX IF NOT EXISTS idx_troops_match_slot ON troops (match_id, slot);
CREATE INDEX IF NOT EXISTS idx_troops_match_q_r ON troops (match_id, q, r);

-- Pending actions/intents per turn
CREATE TABLE IF NOT EXISTS intents (
    match_id UUID NOT NULL,
    turn_number INT NOT NULL,
    troop_id TEXT NOT NULL,
    slot INT NOT NULL,
    action_type TEXT NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (match_id, turn_number, troop_id)
);
CREATE INDEX IF NOT EXISTS idx_intents_match_turn ON intents (match_id, turn_number);

-- Turn deltas (persisted per resolved turn)
CREATE TABLE IF NOT EXISTS turn_deltas (
    match_id UUID NOT NULL,
    turn_number INT NOT NULL,
    delta JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (match_id, turn_number)
);

-- Entrenchment tenure per (hex, controlling player/slot)
CREATE TABLE IF NOT EXISTS entrenchment_tenure (
    match_id UUID NOT NULL,
    q INT NOT NULL,
    r INT NOT NULL,
    controlling_slot INT NOT NULL,
    control_start_turn INT NOT NULL,
    PRIMARY KEY (match_id, q, r, controlling_slot)
);
CREATE INDEX IF NOT EXISTS idx_entrenchment_match_hex
    ON entrenchment_tenure (match_id, q, r);

-- Designated capitals per (match, player slot), mutable only via allowed swap rules
CREATE TABLE IF NOT EXISTS designated_capitals (
    match_id UUID NOT NULL,
    slot INT NOT NULL,
    q INT NOT NULL,
    r INT NOT NULL,
    updated_turn INT NOT NULL DEFAULT 0,
    PRIMARY KEY (match_id, slot)
);
CREATE INDEX IF NOT EXISTS idx_designated_capitals_match_hex
    ON designated_capitals (match_id, q, r);
