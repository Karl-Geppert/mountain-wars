## Why

Matches can stall when players hold little territory: with the current `1 troop per 3 owned hexes` rule, a player owning only their capital receives no income, and reference bots can oscillate without making progress. A small guaranteed capital income reduces deadlock while keeping territory expansion important.

## What Changes

- Add **base capital income**: a player whose designated capital is not enemy-held receives **1 troop per turn** as base income, regardless of owned-hex count.
- Keep **territory income**: players still receive **+1 troop per 3 owned hexes** (default ratio), computed from the owned-hex counter.
- Total income when eligible is `1 (base capital) + floor(owned_hexes / 3)`.
- **Enemy-capital suspension** continues to block all income (base + territory) while the capital is enemy-held.
- Spawned income troops still spawn at the current designated capital and cannot act until the next turn.
- Update economy tests to cover base income and suspension behavior.

## Capabilities

### New Capabilities

<!-- None. -->

### Modified Capabilities

- `economy`: Territory income requirement changes to include guaranteed base capital income when eligible; suspension applies to total income.

## Impact

- **Code:** `src/mountain_wars/services/turns.py` (`_apply_economy_and_victory` income calculation), possibly related balance/constants.
- **Specs:** delta spec for `economy` under this change; main OpenSpec economy spec will be synced on archive if desired.
- **Tests:** economy/integration tests expecting old income values must be updated; add coverage for base income with 1 owned hex and for enemy-capital suspension.
- **Gameplay/balance:** makes elimination harder and games longer on small maps; improves anti-stall behavior. Follow-up: match-level no-progress/stalemate rule (separate change).