param(
  [string]$PythonPath = "C:\Users\yhjoo\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe",
  [string]$ArchiveRoot = "archive"
)

& $PythonPath -m newsclipper.cli --mode live --archive-root $ArchiveRoot --since-hours auto --max-per-query 100 --send-telegram
