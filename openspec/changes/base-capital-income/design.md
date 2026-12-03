## Context

See `proposal.md` for motivation. The current economy implementation in `src/mountain_wars/services/turns.py` (`_apply_economy_and_victory`) awards `income = floor(owned_hexes / 3)` and skips income entirely when that value is `<= 0`, before evaluating capital eligibility/spawn. The economy spec delta in `specs/economy/spec.md` defines the new required behavior.

## Goals / Non-Goals

**Goals:**
- Add base capital income of 1 troop per eligible turn.
- Preserve territory income (`floor(owned_hexes / 3)`).
- Preserve enemy-capital suspension semantics (suspends total income).
- Keep spawning/determinism/idempotency behavior unchanged.

**Non-Goals:**
- Changing spawn location, spawn timing, or troop actionability rules.
- Changing territory ratio configurability beyond existing default behavior.
- Adding a stalemate/repetition rule (separate follow-up change).

## Decisions

### Decision: Compute total eligible income as `1 + floor(owned_hexes / 3)`
- **Rationale:** Simple, predictable, and matches the requested rule. Keeps territory meaningful while preventing zero-income deadlock.
- **Alternative:** Base income 3/turn. Rejected for now as too large a balance swing; would make elimination/capital pressure weaker and prolong games.

### Decision: Apply base income only after capital eligibility check
- **Rationale:** Enemy-capital suspension must block all income. The code should determine capital presence and enemy occupancy, then award `1 + territory` only when eligible.
- **Alternative:** Add base before suspension check. Rejected as easy to accidentally spawn income during occupation.

### Decision: Keep existing troop ID scheme and spawn loop
- **Rationale:** Income troops already use deterministic IDs `t_s{slot}_inc_t{turn}_{i}` and `ON CONFLICT DO NOTHING`. Extending the count preserves idempotency and auditability.
- **Alternative:** New ID format. Rejected; unnecessary churn.

## Risks / Trade-offs

- [Longer games / harder elimination] → Base income is small (1) and still blocked by enemy capital occupation; monitor with playtests/tournaments.
- [Balance shift on small maps] → Territory still matters; follow up with stalemate/no-progress rule if games drag.
- [Existing tests assume old income values] → Update economy tests and any fixtures/golden expectations that assert specific income counts.

## Migration Plan

- Deploy code change with updated tests.
- No DB migration required (logic-only change).
- Rollback: revert income formula to `floor(owned_hexes / 3)` and restore previous tests/spec delta.

## Open Questions

<!-- None. -->