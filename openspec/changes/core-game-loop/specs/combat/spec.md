## Purpose

Resolves attacks with server-authoritative dice that clients cannot forge.

## ADDED Requirements

### Requirement: Server-side dice rolling
The server SHALL roll all dice — one attack die per attacking troop and one defense die per defending troop. Clients SHALL NOT submit die values; any assignment containing die values SHALL be rejected.

#### Scenario: Forged dice rejected
- **WHEN** a client submits an assignment that includes die values instead of indices
- **THEN** the server rejects the assignment as invalid

### Requirement: Attack unit formation
All of a player's troops entering a single target hex during a turn SHALL pool into one attack unit identified by a server-assigned attack_id (unique per target hex and attacking player), contributing one attack die per troop.

#### Scenario: Pooled attack dice
- **WHEN** a player moves 5 troops into the same enemy hex during a turn
- **THEN** the attack unit rolls 5 attack dice against the defender's dice

### Requirement: Dice-state fetch
A participant may fetch the dice-state for an addressable combat step (their attack unit, or their side's pending contest step) within the turn window; the server SHALL return the step's own rolled dice and the opposing rolled dice, each identified by index. For staged sequences, each pending step exposes dice for the troops actually committed/present at that step.

#### Scenario: Fetch dice-state
- **WHEN** an attacker fetches dice-state for an attack where they rolled 3, 4, 6 against a defender's 4, 5
- **THEN** the response lists the attacker's dice by index with values 3, 4, 6 and the opposing dice by index with values 4, 5

### Requirement: Index-based assignment
The attacker SHALL submit the dice pairing by index as an injective mapping — each attack die paired with at most one opposing die and each opposing die paired with at most one attack die. Unpaired dice are unused. For contested-entry pairings, **each side** submits its own index-based assignment for that pairing. Clients SHALL NOT submit die values.

#### Scenario: Valid assignment
- **WHEN** an attacker with 5 attack dice facing 2 defense dice submits pairings of attack dice 3 and 1 to defense dice 2 and 1
- **THEN** the server accepts the injective pairing and resolves only those two pairs

#### Scenario: Non-injective assignment rejected
- **WHEN** an attacker submits an assignment that pairs two attack dice to the same defense die
- **THEN** the server rejects the assignment as invalid

### Requirement: Staged combat steps
Contested-entry pairings and multi-attacker-into-occupied-hex sub-resolutions SHALL be resolved as ordered, server-tracked combat steps within the turn window. For each step the server SHALL roll one die per troop actually committed/present at that step (after prior step losses/occupations), deterministically derived from the turn seed so every intermediate roll is reproducible from the disclosed seed. The step's side(s) fetch dice-state and submit index-only assignments for that step; outcomes and losses apply per step before the next step is exposed. A side reduced to 0 committed troops is out of the contest/sequence.

#### Scenario: Step dice reflect current state
- **WHEN** a contested pairing begins after a participant lost troops in an earlier pairing
- **THEN** the server rolls one die per troop that participant still has committed to the hex for the new pairing

#### Scenario: Sub-resolution dice reflect current defenders
- **WHEN** a later attacker's sub-resolution begins after an earlier attacker occupied the target hex
- **THEN** the defense dice for that sub-resolution are rolled for the troops now present in the hex (the new occupant), not the original defender

### Requirement: Pair resolution
For each paired die, the higher number wins and the losing side loses one troop. In **occupied-hex attacks** (a designated defender exists), ties SHALL be won by the defender. In **contested-entry pairings** (symmetric, no designated defender), a tied pair SHALL produce **no troop loss to either side**. When comparing, any applicable defense modifier (e.g. entrenchment) is applied to the defense die result, capped at 6.

#### Scenario: Defender wins a tie
- **WHEN** an attack die and its paired defense die show equal values (after any applicable defense modifier)
- **THEN** the attacker loses one troop and the defender loses none

### Requirement: Occupied-hex attack outcome
When an attack targets a hex occupied by enemy troops: if all defenders are eliminated the attacker SHALL occupy the hex with surviving troops; otherwise surviving attacking troops SHALL return to their origin hex.

#### Scenario: Successful attack
- **WHEN** an attack eliminates every defending troop
- **THEN** the attacking player occupies the hex with the surviving attack troops

#### Scenario: Failed attack
- **WHEN** an attack leaves at least one defending troop alive
- **THEN** the surviving attacking troops return to the hex they came from

### Requirement: Deterministic player order
Whenever combat or resolution requires a player order, the server SHALL use **ascending slot number of effective players** (canonical roster/slot order).

#### Scenario: Consistent ordering
- **WHEN** multiple players are involved in an ordered combat resolution
- **THEN** the server processes them in ascending effective-player slot number

### Requirement: Multiple attackers into an occupied hex
When two or more players move into the same hex that is occupied by a defender in the same turn, the server SHALL resolve those attacks sequentially in **deterministic player order** (ascending slot) as staged combat steps. For each sub-resolution, the defender SHALL defend with the troops currently present in the hex at that point: defense dice are rolled for those troops for that step, and the attacker fetches dice-state and submits its assignment for that step. The outcome of each sub-resolution SHALL follow the occupied-hex attack outcome rules against the current state, applied before the next sub-resolution is exposed; if a sub-resolution eliminates all defenders and the attacker occupies the hex, subsequent attackers SHALL resolve against the resulting (now occupied or contested, as applicable) state.

#### Scenario: Sequential attacks on a defended hex
- **WHEN** player A and player B both attack hex X occupied by player C in the same turn
- **THEN** the server resolves attacks in ascending slot order of A and B, with C defending with troops present at each sub-resolution and outcomes applied before the next sub-resolution

#### Scenario: Defender eliminated mid-sequence
- **WHEN** the first resolved attacker eliminates all defending troops and occupies the hex
- **THEN** the next attacker’s attack resolves against the new occupant/state of the hex under the applicable combat rules

#### Scenario: Attacker repelled mid-sequence does not advance state
- **WHEN** an attacker's sub-resolution is repelled (failed or unassigned/timed out)
- **THEN** that attacker's surviving troops return to their origin hex and the next sub-resolution proceeds against the hex state left by the prior outcome

### Requirement: Contested entry (pairwise sequential)
When two or more players enter the same unoccupied hex in one turn, the contest SHALL be resolved pairwise in **deterministic player order** (ascending slot of participating effective players). Participants are the players who moved troops into that hex. Pairs SHALL be enumerated in deterministic slot order as `(s1,s2), (s1,s3), (s2,s3), ...` and resolved as **sequential pairwise staged steps with cumulative losses**: in pair order, the two sides contest with the troops they still have committed to that hex (after prior pair losses), the server rolls one attack die per such troop for each side for that pairing, **each side fetches dice-state and submits index assignments for that pairing**, and losses are applied immediately; a side reduced to 0 committed troops is out of the contest. A **tied pair produces no troop loss to either side** (symmetric — no designated defender). A side that does not submit its assignment for a required pairing **forfeits that pairing** (each of its committed troops paired in that pairing loses its comparison; i.e. it takes maximal losses for that pairing). After all pairs, if exactly one side retains >= 1 troop it SHALL occupy the hex; otherwise no side occupies the hex and all surviving committed troops SHALL return to their origin hexes.

#### Scenario: Two-way contested entry
- **WHEN** two players enter the same empty hex and both retain troops after resolution
- **THEN** neither player occupies the hex and both sides' surviving troops return to their origin hexes

#### Scenario: Three-way contested entry repels all
- **WHEN** three players enter the same empty hex and, after pairwise sequential resolution in slot order, no single side is the sole survivor occupying the hex
- **THEN** no player occupies the hex and all surviving troops return to their origin hexes

#### Scenario: Sole survivor occupies
- **WHEN** after pairwise sequential resolution exactly one participating side retains troops
- **THEN** that side occupies the hex with its surviving committed troops

#### Scenario: Tied contested pair eliminates no one
- **WHEN** a paired attack die and defense die in a contested pairing show equal values (no defense modifier applies)
- **THEN** neither side loses a troop for that pair

#### Scenario: Both sides assign a contested pairing
- **WHEN** a contested pairing is pending and both sides submit index-only assignments for that pairing before the deadline
- **THEN** the server resolves the pairing from the submitted pairings and applies losses immediately before the next pairing is exposed

### Requirement: Timeout repel
An attack whose required assignment is not submitted by the end of the turn window SHALL be repelled: the attacking troops return to their origin hex and do not occupy the target. With staged combat steps, timeouts apply **per pending step**: an occupied-hex attacker whose sub-resolution assignment is missing is repelled (the sequence continues against the resulting state), and a contested-entry side whose pairing assignment is missing **forfeits that pairing** (maximal losses for that pairing among its still-committed troops). Pending steps at window close — whether by deadline or early resolution via explicit all-pass — resolve with these rules.

#### Scenario: Slow attacker repelled
- **WHEN** an attacker fails to submit a dice assignment before the turn window closes
- **THEN** the attack is repelled and the attacking troops return to their origin hex

#### Scenario: Contested side forfeits unassigned pairing
- **WHEN** a contested pairing is pending at window close and one side has not submitted its assignment for that pairing
- **THEN** that side forfeits the pairing (loses each of its compared pairs' troops for that pairing) and the contest continues deterministically per the cumulative-loss rules

### Requirement: Committed attacks
An attack declaration SHALL be irrevocable once made; a player MAY NOT retract an attack after the dice are rolled.

#### Scenario: No retraction
- **WHEN** an attacker attempts to withdraw a declared attack after dice-state is available
- **THEN** the server rejects the withdrawal and the attack proceeds to resolution

### Requirement: Entrenchment bonus (defense)
A hex becomes **entrenched** for its controlling player after that player has continuously controlled/occupied the hex for more than 3 turns. Control tenure starts when the player gains control/occupies the hex (turn **T**, including initial placement at match start treated as turn 1 control); the hex is entrenched for that player beginning at turn **T+4** while control remains continuous. When a hex is entrenched for the defending player, **all defending troops in that hex** receive **+1 to their defense die results** (defense-only), **capped at 6**. Friendly reinforcements entering an entrenched hex controlled by the same player assume the bonus. Entrenchment tenure resets when the player loses control/occupancy of the hex.

#### Scenario: Hex becomes entrenched
- **WHEN** a player continuously controls a hex from turn T through turn T+3
- **THEN** starting at turn T+4, defending troops in that hex receive +1 to defense die results (capped at 6) while control remains continuous

#### Scenario: Initial placement can entrench
- **WHEN** a player retains continuous control of their starting capital from initial placement (turn 1)
- **THEN** the capital becomes entrenched for that player at turn 5 if never lost

#### Scenario: Reinforcements gain hex bonus
- **WHEN** friendly troops move into a hex that is entrenched for their controlling player
- **THEN** those defending troops receive the entrenchment bonus while defending that hex

#### Scenario: Entrenchment resets on loss of control
- **WHEN** the controlling player loses control/occupancy of a hex
- **THEN** entrenchment tenure for that player on that hex resets (a subsequent occupier starts a new tenure)
