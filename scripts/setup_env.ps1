$envPath = Join-Path (Get-Location) ".env"

$naverClientId = Read-Host "NAVER_CLIENT_ID"
$naverClientSecret = Read-Host "NAVER_CLIENT_SECRET"
$dartApiKey = Read-Host "DART_API_KEY (optional)"
$telegramBotToken = Read-Host "TELEGRAM_BOT_TOKEN (optional)"
$telegramChatId = Read-Host "TELEGRAM_CHAT_ID (optional)"
$emailSmtpHost = Read-Host "EMAIL_SMTP_HOST (optional, e.g. smtp.gmail.com)"
$emailSmtpPort = Read-Host "EMAIL_SMTP_PORT (optional, default 587)"
$emailUsername = Read-Host "EMAIL_SMTP_USERNAME (optional)"
$emailPassword = Read-Host "EMAIL_SMTP_PASSWORD/app password (optional)"
$emailFrom = Read-Host "EMAIL_FROM (optional)"
$emailTo = Read-Host "EMAIL_TO (optional)"

if ([string]::IsNullOrWhiteSpace($emailSmtpPort)) {
  $emailSmtpPort = "587"
}

$lines = @(
  "NAVER_CLIENT_ID=$naverClientId",
  "NAVER_CLIENT_SECRET=$naverClientSecret",
  "DART_API_KEY=$dartApiKey",
  "TELEGRAM_BOT_TOKEN=$telegramBotToken",
  "TELEGRAM_CHAT_ID=$telegramChatId",
  "EMAIL_SMTP_HOST=$emailSmtpHost",
  "EMAIL_SMTP_PORT=$emailSmtpPort",
  "EMAIL_SMTP_USERNAME=$emailUsername",
  "EMAIL_SMTP_PASSWORD=$emailPassword",
  "EMAIL_FROM=$emailFrom",
  "EMAIL_TO=$emailTo",
  "EMAIL_USE_TLS=true",
  "OUTPUT_DIR=output"
)

Set-Content -Path $envPath -Value $lines -Encoding UTF8
Write-Host ".env saved. Do not share this file."
