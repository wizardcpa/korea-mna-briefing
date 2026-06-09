$botToken = Read-Host "TELEGRAM_BOT_TOKEN"

if ([string]::IsNullOrWhiteSpace($botToken)) {
  Write-Host "Token is empty."
  exit 1
}

$url = "https://api.telegram.org/bot$botToken/getUpdates"

try {
  $response = Invoke-RestMethod -Uri $url -Method Get
} catch {
  Write-Host "Failed to call Telegram getUpdates."
  Write-Host $_.Exception.Message
  exit 1
}

if (-not $response.ok) {
  Write-Host "Telegram API returned an error."
  $response | ConvertTo-Json -Depth 8
  exit 1
}

if (-not $response.result -or $response.result.Count -eq 0) {
  Write-Host "No updates found."
  Write-Host "Open your bot in Telegram, press Start, send any message such as 'hi', then run this script again."
  exit 0
}

Write-Host "Found chat candidates:"
foreach ($update in $response.result) {
  $message = $update.message
  if (-not $message) {
    $message = $update.channel_post
  }
  if (-not $message) {
    continue
  }

  $chat = $message.chat
  $label = $chat.username
  if ([string]::IsNullOrWhiteSpace($label)) {
    $label = $chat.title
  }
  if ([string]::IsNullOrWhiteSpace($label)) {
    $label = (($chat.first_name, $chat.last_name) -join " ").Trim()
  }

  Write-Host ""
  Write-Host "TELEGRAM_CHAT_ID=$($chat.id)"
  Write-Host "type=$($chat.type)"
  Write-Host "name=$label"
  Write-Host "last_message=$($message.text)"
}

