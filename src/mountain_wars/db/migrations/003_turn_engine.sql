-- Turn engine scaffolding (M4)

ALTER TABLE matches ADD COLUMN IF NOT EXISTS current_turn_seed BIGINT;
ALTER TABLE matches ADD COLUMN IF NOT EXISTS window_started_at TIMESTAMPTZ;
ALTER TABLE matches ADD COLUMN IF NOT EXISTS window_ends_at TIMESTAMPTZ;
ALTER TABLE matches ADD COLUMN IF NOT EXISTS actions_submitted JSONB DEFAULT '{}'::jsonb;

-- Action log per turn for auditing
CREATE TABLE IF NOT EXISTS turn_actions (
    match_id UUID NOT NULL,
    turn_number INT NOT NULL,
    slot INT NOT NULL,
    troop_id TEXT NOT NULL,
    action_type TEXT NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    submitted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (match_id, turn_number, troop_id)
);
CREATE INDEX IF NOT EXISTS idx_turn_actions_match_turn ON turn_actions (match_id, turn_number);
CREATE INDEX IF NOT EXISTS idx_intents_match_turn_slot ON intents (match_id, turn_number, slot);
