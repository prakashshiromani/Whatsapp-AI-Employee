# cloud-migrate.ps1 - Neon (cloud) par migration + seed, ek command me.
#
# Usage (project root se):
#   .\scripts\cloud-migrate.ps1
# Execution policy roke to:
#   powershell -ExecutionPolicy Bypass -File .\scripts\cloud-migrate.ps1
#
# Ye script sirf cloud migration/seed ke liye hai - tests kabhi cloud par nahi.
# DATABASE_URL sirf script ke samay ke liye lagta hai; script khatm hote hi
# env hat jata hai, terminal local (.env) par hi rehta hai.

$ErrorActionPreference = 'Stop'

# Project root = is script ke folder (scripts) ka parent.
$root = Split-Path -Parent $PSScriptRoot
$python = [System.IO.Path]::GetFullPath((Join-Path $root '..\.venv\Scripts\python.exe'))
if (-not (Test-Path $python)) {
    Write-Host "Python nahi mila: $python"
    Write-Host "Script band kar diya. Kuch nahi chala."
    exit 1
}

# Neon DATABASE_URL chhupa kar maango (screen par password nahi dikhega).
$secureUrl = Read-Host 'Neon DATABASE_URL paste karo' -AsSecureString
$bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureUrl)
try {
    $url = [System.Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
}
finally {
    [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
}
if ($null -eq $url) { $url = '' }
$url = $url.Trim()

if ([string]::IsNullOrWhiteSpace($url)) {
    Write-Host 'URL khaali hai. Script band kar diya, kuch nahi chala.'
    exit 1
}

# Host jaanch: neon.tech na ho to chetaavni + confirm (local par galti rokne ke liye).
if ($url -notmatch 'neon\.tech') {
    Write-Host 'CHETAAVNI: URL me neon.tech nahi hai. Ye local database ho sakta hai!'
    $confirm = (Read-Host 'Phir bhi chalana hai? (haan/na)').Trim()
    if ($confirm -notmatch '^(haan|yes|y)$') {
        Write-Host 'Band kar diya. Kuch nahi chala.'
        exit 0
    }
}

# Password chhupa kar host dikhao (URL kabhi poora print nahi hota).
$masked = $url -replace '://[^@]*@', '://***@'
Write-Host "Cloud database: $masked"

$ok = $false
Push-Location $root
try {
    $env:DATABASE_URL = $url

    Write-Host 'Migration chal raha hai...'
    & $python -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) {
        throw "Migration fail ho gaya (exit code $LASTEXITCODE)."
    }
    Write-Host 'Migration ho gaya.'

    Write-Host 'Seed chal raha hai...'
    & $python -m app.db.seed
    if ($LASTEXITCODE -ne 0) {
        throw "Seed fail ho gaya (exit code $LASTEXITCODE)."
    }
    Write-Host 'Seed ho gaya.'

    $ok = $true
}
catch {
    Write-Host "Ruk gaya: $($_.Exception.Message)"
}
finally {
    # Env hamesha hatao - migration fail ho tab bhi.
    Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
    $url = $null
    Pop-Location
}

if ($ok) {
    Write-Host 'Ho gaya. Env hat gaya hai - ab tests local par chalenge.'
}
else {
    Write-Host 'Env hat gaya hai - terminal local (.env) par hi hai. Upar wala error theek karke dobara chalao.'
    exit 1
}
