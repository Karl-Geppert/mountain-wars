-- Match lifecycle, bot identity, and per-match credentials (M3)

-- Extend matches for lifecycle/params
ALTER TABLE matches ADD COLUMN IF NOT EXISTS lobby_expires_at TIMESTAMPTZ;
ALTER TABLE matches ADD COLUMN IF NOT EXISTS creator_slot INT;
ALTER TABLE matches ADD COLUMN IF NOT EXISTS creator_bot_id TEXT;
ALTER TABLE matches ADD COLUMN IF NOT EXISTS world_spec JSONB;
ALTER TABLE matches ADD COLUMN IF NOT EXISTS world_definition JSONB;
ALTER TABLE matches ADD COLUMN IF NOT EXISTS roster_frozen BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE matches ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

-- Registered bots (global identity)
CREATE TABLE IF NOT EXISTS bots (
    bot_id TEXT PRIMARY KEY,
    secret TEXT NOT NULL,
    name TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Per-match roster and credentials (slot binding)
CREATE TABLE IF NOT EXISTS match_players (
    match_id UUID NOT NULL,
    slot INT NOT NULL,
    bot_id TEXT NOT NULL,
    player_id TEXT NOT NULL,
    role TEXT NOT NULL, -- creator|player
    match_token TEXT NOT NULL UNIQUE,
    joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (match_id, slot),
    UNIQUE (match_id, bot_id),
    UNIQUE (match_id, player_id)
);
CREATE INDEX IF NOT EXISTS idx_match_players_match ON match_players (match_id);
CREATE INDEX IF NOT EXISTS idx_match_players_token ON match_players (match_token);
CREATE INDEX IF NOT EXISTS idx_matches_state ON matches (state);
CREATE INDEX IF NOT EXISTS idx_matches_lobby_expires ON matches (lobby_expires_at);
