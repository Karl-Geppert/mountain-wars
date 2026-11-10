## Purpose

Mutation testing that proves the test battery actually catches faults.

## ADDED Requirements

### Requirement: Mutation score gate
CI SHALL run mutation testing (mutmut) on the game engine and SHALL fail the build when the mutation score falls below 80 percent.

#### Scenario: Score below gate
- **WHEN** the mutation score of the engine is below 80 percent
- **THEN** the CI build fails and the surviving mutations are reported

### Requirement: Surviving mutations block merge
Every surviving mutation SHALL be either killed by a test or explicitly justified; a build with unjustified survivors SHALL NOT pass.

#### Scenario: Survivor blocks merge
- **WHEN** a mutation survives the test suite without a justification entry
- **THEN** the build is marked failed and the survivor is listed for remediation

### Requirement: Mutation reporting
Each mutation run SHALL report the score, the list of survivors, and the per-module breakdown.

#### Scenario: Report generation
- **WHEN** a mutation run completes
- **THEN** a report with score, survivors, and per-module breakdown is produced and archived as a CI artifact
