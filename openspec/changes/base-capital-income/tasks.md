## 1. Economy logic

- [x] 1.1 Update `_apply_economy_and_victory` in `src/mountain_wars/services/turns.py` to award `1 + floor(owned_hexes / 3)` income when the player's designated capital is not enemy-held, and 0 when enemy-held; verify with a targeted unit/DB test that a player owning 1 hex with safe capital receives 1 troop.
- [x] 1.2 Ensure enemy-capital suspension blocks base+territory income; verify with a test where capital is enemy-held and player receives 0 troops despite owned hexes.

## 2. Tests and regression

- [x] 2.1 Update existing economy tests that assert old income amounts to the new formula; verify `pytest tests/test_db_economy_m6.py -q` passes.
- [x] 2.2 Run relevant regression tests (`pytest -m "not db"` or targeted DB suite as available) and verify no regressions from the income change.

## 3. Documentation

- [x] 3.1 Update player-facing and bot-authoring docs (e.g. `docs/PLAYER_RULES.md`, `docs/BOT_AUTHORING.md`) to reflect base capital income + territory income and enemy-capital suspension; verify docs match the new spec.