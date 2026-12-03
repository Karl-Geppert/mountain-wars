# Mountain Wars — Player Rules (v1)

> Player-facing summary of the current **v1 Domination** rules.  
> Canonical sources: `openspec/changes/core-game-loop/specs/` and `openspec/changes/core-game-loop/openapi.yaml`. If this guide and the specs ever differ, the specs win.

## The big picture

Mountain Wars is a **server-authoritative, turn-based strategy game** on a hex map. You command troops, explore through fog of war, capture territory, fight with dice, and try to be the last player standing.

- **Players:** 2–4 per match (v1 Domination)
- **Turns:** timed window (default **30 seconds**)
- **Map:** hexagonal grid using axial coordinates `(q, r)`
- **Fog of war:** you only see what your troops can see
- **Dice:** rolled by the server; clients never submit die values

## Map

- The map is a **hexagonal region of radius `R`** centered at `(0,0)`.  
  A hex is in-bounds if `max(|q|, |r|, |q+r|) <= R`.
- Total hexes: `3R(R+1) + 1`.
- Terrain types: **land**, **water**, **city**.
- **Water** blocks normal movement and gives no territory income. Cities/capitals are not placed on water.
- **Fords** are special water hexes that are crossable (one hex wide, with land on opposite sides). Fords behave as passable terrain but still count as water for income/city rules.
- **Non-capital city** hexes have no special v1 bonus; they behave like ordinary land (unless designated as a capital).

### How big is “big”?

Movement is **one hex per troop per turn** (see Actions). On a large map, distance matters:

| Map radius `R` | Total hexes | Approx. diameter (corner-to-corner) | One-way crossing at 1 hex/turn |
|---:|---:|---:|---:|
| 10 | 331 | ~20 | ~20 turns |
| 50 | 7,651 | ~100 | ~100 turns |
| 577 | ~1,000,579 | ~1,154 | ~1,154 turns |

A million-hex board means a troop dispatch can take on the order of **a thousand turns** to cross the map. Plan logistics, not just battles.

## Troops and actions

Each troop may perform **at most one action per turn**. The troop actions are:

| Action | What it does |
|---|---|
| **Move** | Move exactly **1 adjacent hex** to land or a ford. Moving into an adjacent **enemy-occupied** hex declares an attack. Moving into an adjacent **friendly-occupied** hex merges/stacks with friendly troops. |
| **Defend** | Hold position. If attacked, the troop contributes a defense die. |
| **Look** | Scout: reveals hexes within **2 hexes** of that troop for the **remainder of the current turn** (then visibility returns to normal). |
| **Retreat** | Move to an adjacent hex **occupied by friendly troops only**. Cannot retreat to empty, enemy, or impassable water hexes. If the destination is no longer friendly at resolution, the troop holds. |

**Pass** is a player-level declaration (not a troop action): it means you have no further actions this turn. Passing does **not** consume troop actions.

### Important movement/combat notes

- **Attack is a move.** You don’t submit a separate “attack” action; you move into an enemy hex.
- **One hex at a time.** There is no multi-hex movement in a single turn.
- **Stacking is unlimited** for friendly troops on the same hex.
- **Simultaneous resolution.** Intents are resolved from start-of-turn positions. If an intent becomes invalid at resolution, that troop usually **holds**.
- **Head-on swaps** of valid move intents can resolve as a simultaneous exchange.
- **Friendly converging moves** to the same passable hex can merge.

## Turn lifecycle

Default turn window: **30 seconds** (configurable per match).

1. **Window (declare/fetch/assign).** Players submit troop actions, fetch state, and handle combat dice assignments. A pending combat assignment keeps the window open until deadline (even if all troop actions are submitted).
2. **Resolve intents.** Server resolves intents simultaneously from start-of-turn state, advances staged combat, applies movement/ownership, and applies 2-player mutual capital swap rules when applicable.
3. **Income.** Eligible players receive base capital income plus territory income; new troops spawn at their current designated capital. **Troops spawned this turn cannot act until the next turn.**
4. **Win check & advance.** Elimination/victory/draw evaluated; next turn starts or match ends.

### Inactive / timeout behavior

- If you submit nothing, your troops **hold/defend**.
- Unassigned attacks can be **repelled/forfeited** by timeout rules depending on combat step type.
- Turn can resolve early when every player has passed or all troops have acted, **but** pending combat assignments still matter (early resolution applies timeout/forfeit rules for unresolved required assignments).

## Fog of war

- You see a hex’s terrain/occupancy only while at least one of your troops **occupies or is adjacent** to it.
- When you lose sight, that knowledge is **forgotten** from future state responses (unseen hexes become unknown).
- **Look** extends vision to distance 2 for the **current turn only**.

## Combat (dice)

Combat is **server-authoritative**. The server rolls all dice.

- **Attack dice:** 1 per attacking troop.
- **Defense dice:** 1 per defending troop present in the combat step.
- Players submit **index-based assignments** (which die pairs with which die), never die values.
- **Pair resolution:** higher number wins; loser loses one troop.
- **Ties:** defender wins ties in **occupied-hex attacks**. In **contested-entry pairings** (symmetric, no designated defender), ties cause **no loss** to either side.
- **Occupied hex outcome:** if all defenders eliminated, attackers occupy with survivors; otherwise surviving attackers return to origin.
- **Contested entry:** multiple players entering same empty hex resolve pairwise/sequentially by slot order; if exactly one side survives, it occupies; otherwise survivors return.
- **Multiple attackers into occupied hex:** resolved sequentially in deterministic slot order; each sub-resolution uses troops currently present at that step.
- **Timeouts:** missing required assignment causes repel/forfeit per combat-step rules.

The server discloses the turn RNG seed after resolution so rolls can be audited/reproduced.

## Economy, capitals, and victory

### Starting state
- Match starts in **LOBBY**, becomes **ACTIVE** when creator starts with at least 2 joined players.
- Each joined player starts with **`starting_troops_per_player`** troops (default 3, within allowed bounds) stacked on their designated capital, and owns only that capital.
- Unfilled slots’ designated capitals revert to normal unowned non-capital hexes.

### Income
- During Income step: **1 base troop** if your designated capital is not enemy-held, plus **1 troop per 3 owned hexes** by default (configurable ratio), from owned-hex count. Total: `1 + floor(owned_hexes / 3)`.
- New troops spawn at your **current designated capital**.
- If your capital is occupied by enemy troops at income evaluation, you get **no income** that turn (base + territory).
- Spawned troops cannot act until next turn.

### Domination (v1)
- **Capital capture** gives income denial/control pressure; it is **not** an instant win in v1 Domination.
- **2-player mutual capital capture in same turn:** capitals swap at end of resolution; income is then evaluated normally.
- **Elimination:** a player is eliminated when they have **0 troops at end of turn after income**. (0 before income can still respawn if eligible.)
- **Victory:** last player standing wins.
- **Draw:** if all remaining players are eliminated in the same turn, the match is a draw.
- **No-progress stalemate:** if no meaningful progress occurs for the configured threshold (default 50 turns), the match ends by tiebreaker among players with >=1 alive troop: (1) most owned hexes, (2) most alive troops, (3) most designated capitals currently occupied (active or eliminated players), (4) most other players wiped out (credited eliminations), (5) draw.

## Practical tips

- On large maps, moving 1 hex/turn means logistics are slow — protect your capital and plan ahead.
- Use `look` to scout before committing troops.
- Don’t forget dice assignments: pending combat steps can keep the window open, and missing them can forfeit/repel.
- Territory income comes from owned hexes, but spawns only at your capital — losing capital access hurts fast.