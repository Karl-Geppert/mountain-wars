-- Staged combat: contests and steps (design decision 37, tasks 5.11)

CREATE TABLE IF NOT EXISTS combat_contests (
    match_id UUID NOT NULL,
    turn_number INT NOT NULL,
    contest_id TEXT NOT NULL,
    kind TEXT NOT NULL, -- occupied | contested_entry
    target_q INT NOT NULL,
    target_r INT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active', -- active | resolved
    winner_slot INT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (match_id, contest_id)
);
CREATE INDEX IF NOT EXISTS idx_contests_match_turn ON combat_contests (match_id, turn_number);

CREATE TABLE IF NOT EXISTS combat_steps (
    match_id UUID NOT NULL,
    contest_id TEXT NOT NULL,
    step_index INT NOT NULL,
    kind TEXT NOT NULL, -- occupied | contested_pair
    side_a_slot INT NOT NULL,
    side_b_slot INT,
    requires_b_assignment BOOLEAN NOT NULL DEFAULT FALSE,
    dice_a JSONB NOT NULL DEFAULT '[]'::jsonb, -- list of ints (side a = attacker side)
    dice_b JSONB NOT NULL DEFAULT '[]'::jsonb,
    committed_a INT NOT NULL DEFAULT 0,
    committed_b INT NOT NULL DEFAULT 0,
    pairs_a JSONB, -- submitted assignment of side a: [[own_index, opposing_index], ...]
    pairs_b JSONB, -- submitted assignment of side b (contested pairs only)
    status TEXT NOT NULL DEFAULT 'awaiting_assignment', -- awaiting_assignment|resolved|repelled|forfeited
    outcome JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    resolved_at TIMESTAMPTZ,
    PRIMARY KEY (match_id, contest_id, step_index)
);
CREATE INDEX IF NOT EXISTS idx_steps_match_contest ON combat_steps (match_id, contest_id);

-- Link attack units to their contest (steps sequence resolution per contest)
ALTER TABLE attacks ADD COLUMN IF NOT EXISTS contest_id TEXT;
CREATE INDEX IF NOT EXISTS idx_attacks_contest ON attacks (match_id, contest_id);

-- Legacy pre-staged dice/pair tables are replaced by per-step dice/assignments
DROP TABLE IF EXISTS attack_pairs;
DROP TABLE IF EXISTS attack_dice;
