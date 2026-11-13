-- Combat / attacks scaffolding (M5)

CREATE TABLE IF NOT EXISTS attacks (
    match_id UUID NOT NULL,
    turn_number INT NOT NULL,
    attack_id TEXT NOT NULL,
    attacker_slot INT NOT NULL,
    defender_slot INT,
    target_q INT NOT NULL,
    target_r INT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'occupied', -- occupied | contested
    status TEXT NOT NULL DEFAULT 'awaiting_assignment', -- awaiting_assignment|assigned|resolved|repelled
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (match_id, attack_id)
);
CREATE INDEX IF NOT EXISTS idx_attacks_match_turn ON attacks (match_id, turn_number);
CREATE INDEX IF NOT EXISTS idx_attacks_match_turn_attacker ON attacks (match_id, turn_number, attacker_slot);

CREATE TABLE IF NOT EXISTS attack_troops (
    match_id UUID NOT NULL,
    attack_id TEXT NOT NULL,
    troop_id TEXT NOT NULL,
    slot INT NOT NULL,
    origin_q INT NOT NULL,
    origin_r INT NOT NULL,
    alive_after BOOLEAN NOT NULL DEFAULT TRUE,
    PRIMARY KEY (match_id, attack_id, troop_id)
);
CREATE INDEX IF NOT EXISTS idx_attack_troops_match_attack ON attack_troops (match_id, attack_id);

CREATE TABLE IF NOT EXISTS attack_dice (
    match_id UUID NOT NULL,
    attack_id TEXT NOT NULL,
    side TEXT NOT NULL, -- attacker | defender
    die_index INT NOT NULL,
    value INT NOT NULL,
    PRIMARY KEY (match_id, attack_id, side, die_index)
);

CREATE TABLE IF NOT EXISTS attack_pairs (
    match_id UUID NOT NULL,
    attack_id TEXT NOT NULL,
    attacker_index INT NOT NULL,
    defender_index INT NOT NULL,
    PRIMARY KEY (match_id, attack_id, attacker_index, defender_index)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_attack_pairs_defender_unique
    ON attack_pairs (match_id, attack_id, defender_index);
