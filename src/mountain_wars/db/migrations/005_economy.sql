-- Economy/victory scaffolding (M6)

ALTER TABLE match_players ADD COLUMN IF NOT EXISTS eliminated BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE match_players ADD COLUMN IF NOT EXISTS eliminated_turn INT;
ALTER TABLE matches ADD COLUMN IF NOT EXISTS winner_slot INT;
ALTER TABLE matches ADD COLUMN IF NOT EXISTS finished_at TIMESTAMPTZ;
ALTER TABLE matches ADD COLUMN IF NOT EXISTS result TEXT; -- win|draw|cancelled
