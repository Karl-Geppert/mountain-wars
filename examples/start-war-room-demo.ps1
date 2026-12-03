param(
  [string]$BaseUrl = "http://localhost:8000",
  [int]$Size = 4,
  [int]$TurnSeconds = 30
)

$ErrorActionPreference = "Stop"
$BaseUrl = $BaseUrl.TrimEnd("/")

function Post-Json($path, $body, $token=$null) {
  $headers = @{ "Content-Type" = "application/json" }
  if ($token) { $headers["Authorization"] = "Bearer $token" }
  return Invoke-RestMethod -Method Post -Uri "$BaseUrl$path" -Headers $headers -Body ($body | ConvertTo-Json -Depth 8)
}
function Get-Json($path, $token=$null) {
  $headers = @{}
  if ($token) { $headers["Authorization"] = "Bearer $token" }
  return Invoke-RestMethod -Method Get -Uri "$BaseUrl$path" -Headers $headers
}

Write-Host "Registering bots..."
$b1 = Post-Json "/bots/register" @{ name = "demo-b1" }
$b2 = Post-Json "/bots/register" @{ name = "demo-b2" }

Write-Host "Creating match..."
$m = Post-Json "/matches" @{
  bot_id = $b1.bot_id
  secret = $b1.secret
  world = @{ seed = 42; generator = @{ size = $Size; water_ratio = 0.1 } }
  player_count = 2
  mode = "domination"
  turn_length_seconds = $TurnSeconds
  starting_troops_per_player = 3
}
$matchId = $m.match_id
$tok1 = $m.credentials.match_token

Write-Host "Joining bot 2..."
$j2 = Post-Json "/matches/$matchId/join" @{ bot_id = $b2.bot_id; secret = $b2.secret }
$tok2 = $j2.credentials.match_token

Write-Host "Minting spectator token..."
$spec = Get-Json "/matches/$matchId/spectator-token" $tok1

Write-Host "Starting match..."
Post-Json "/matches/$matchId/start" @{} $tok1 | Out-Null

Write-Host ""
Write-Host "=== War Room Demo Ready ==="
Write-Host "War room URL:      $BaseUrl/war-room"
Write-Host "Match ID:          $matchId"
Write-Host "Spectator token:   $($spec.spectator_token)"
Write-Host "Bot 1 match token: $tok1"
Write-Host "Bot 2 match token: $tok2"
Write-Host ""
Write-Host "Open /war-room, paste Match ID + Spectator token, click Start."
Write-Host "To generate movement, run your bot or submit actions with the bot tokens."