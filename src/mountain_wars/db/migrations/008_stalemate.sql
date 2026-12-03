-- No-progress stalemate and elimination attribution

ALTER TABLE matches
  ADD COLUMN IF NOT EXISTS no_progress_turns INT NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS no_progress_threshold INT NOT NULL DEFAULT 50,
  ADD COLUMN IF NOT EXISTS end_reason TEXT NULL;

ALTER TABLE match_players
  ADD COLUMN IF NOT EXISTS eliminated_by_slot INT NULL;