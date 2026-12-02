<#
One-click cloud deploy: publishes this project to GitHub (public repo = unlimited free
Actions minutes), stores your Telegram credentials from .env as encrypted secrets,
and starts the scheduled monitor. Run from this folder:  .\deploy.ps1
#>
Set-Location $PSScriptRoot
$RepoName = "no_wick_alert"

function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}
function Run($cmd) { & $cmd @args; if ($LASTEXITCODE -ne 0) { throw "Command failed: $cmd $args" } }

# 1. Tools
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    winget install --id Git.Git -e --accept-source-agreements --accept-package-agreements
    Refresh-Path
}
if (-not (Get-Command gh -ErrorAction SilentlyContinue)) {
    winget install --id GitHub.cli -e --accept-source-agreements --accept-package-agreements
    Refresh-Path
}
if (-not (Get-Command gh -ErrorAction SilentlyContinue)) { throw "GitHub CLI install failed. Install from https://cli.github.com and re-run." }

# 2. GitHub login (browser, one time)
gh auth status 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    Run gh auth login --hostname github.com --web --git-protocol https --scopes "repo,workflow"
} elseif (-not ((gh auth status 2>&1) -match "workflow")) {
    Run gh auth refresh --hostname github.com --scopes "repo,workflow"
}

# 3. Telegram credentials from .env (prompt only if missing)
$envVals = @{}
if (Test-Path .env) {
    Get-Content .env | ForEach-Object {
        if ($_ -match '^\s*([A-Za-z_]+)\s*=\s*(.*?)\s*$' -and -not $_.TrimStart().StartsWith("#")) { $envVals[$Matches[1]] = $Matches[2] }
    }
}
foreach ($k in "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID") {
    if (-not $envVals[$k] -or $envVals[$k] -like "PASTE_*") { $envVals[$k] = Read-Host "Enter $k" }
}

# 4. Create repo and push code
$login = (gh api user --jq .login).Trim()
if (-not (Test-Path .git)) { Run git init -b main }
if (-not (git config user.name)) { Run git config user.name $login }
if (-not (git config user.email)) { Run git config user.email "$login@users.noreply.github.com" }
Run git add -A
git diff --cached --quiet
if ($LASTEXITCODE -ne 0) { Run git commit -m "Deploy no-wick alert to GitHub Actions" }
Run git branch -M main

gh repo view "$login/$RepoName" 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    Run gh repo create "$login/$RepoName" --public --source . --remote origin
} elseif (-not (git remote get-url origin 2>$null)) {
    Run git remote add origin "https://github.com/$login/$RepoName.git"
}
Run git push -u origin main

# 5. Secrets, then trigger a Telegram test and the first monitor run
$repo = "$login/$RepoName"
$envVals["TELEGRAM_BOT_TOKEN"] | gh secret set TELEGRAM_BOT_TOKEN --repo $repo
$envVals["TELEGRAM_CHAT_ID"] | gh secret set TELEGRAM_CHAT_ID --repo $repo
foreach ($k in "SYMBOLS", "TIMEFRAMES", "DELTA_API_BASE") {
    if ($envVals[$k]) { gh variable set $k --repo $repo --body $envVals[$k] }
}
gh workflow enable monitor.yml --repo $repo 2>$null | Out-Null

$started = $false
foreach ($i in 1..6) {
    gh workflow run monitor.yml --repo $repo -f test_telegram=true 2>$null
    if ($LASTEXITCODE -eq 0) { $started = $true; break }
    Start-Sleep -Seconds 5
}
if ($started) { Start-Sleep -Seconds 3; gh workflow run monitor.yml --repo $repo }

Write-Host ""
Write-Host "Done. You should receive a Telegram test message within a minute." -ForegroundColor Green
Write-Host "Monitor runs every ~5 min: https://github.com/$repo/actions"
