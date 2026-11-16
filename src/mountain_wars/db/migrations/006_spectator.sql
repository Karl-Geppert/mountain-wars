-- Spectator token (M8/war-room, Policy A)

ALTER TABLE matches ADD COLUMN IF NOT EXISTS spectator_token TEXT;
ALTER TABLE matches ADD COLUMN IF NOT EXISTS spectator_token_created_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_matches_spectator_token ON matches (spectator_token);
