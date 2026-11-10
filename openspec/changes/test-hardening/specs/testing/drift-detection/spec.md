## Purpose

Detection of API contract drift and behavioral drift between releases.

## ADDED Requirements

### Requirement: OpenAPI contract drift detection
CI SHALL diff the published OpenAPI document against the previous release and SHALL fail the build on breaking changes unless explicitly marked as intentional.

#### Scenario: Breaking change detected
- **WHEN** a pull request removes or renames a response field in the OpenAPI document
- **THEN** the drift check fails and reports the breaking difference

### Requirement: Golden-master behavioral drift detection
The system SHALL replay recorded golden-master games against the current build and SHALL fail the build when any turn result diverges from the recording.

#### Scenario: Behavioral divergence caught
- **WHEN** a change alters resolution behavior so a replayed golden-master game produces a different turn result
- **THEN** the drift check fails and reports the first divergent turn

### Requirement: Drift report
Each drift run SHALL produce a report listing contract differences and behavioral divergences with enough detail to diagnose them.

#### Scenario: Diagnosable report
- **WHEN** a drift run detects differences
- **THEN** the report identifies the affected endpoints or turn numbers and the nature of each difference
