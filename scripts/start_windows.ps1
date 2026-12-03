param([string]$SelfTestReport)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$cache = Join-Path (Get-Location).Path '.cache\windows-launcher'
$envDir = Join-Path $cache 'venv'
$python = Join-Path $envDir 'Scripts\python.exe'
$engine = Join-Path (Get-Location).Path 'app\Pikafish\src'
New-Item -ItemType Directory -Force -Path $cache | Out-Null

function Get-Archive($uri, $file, $sha) {
    if ((Test-Path -LiteralPath $file) -and (Get-FileHash -LiteralPath $file).Hash -eq $sha) { return }
    & curl.exe --fail --location --retry 3 --output "$file.part" $uri
    if ($LASTEXITCODE -ne 0) { throw "Download failed: $uri" }
    if ((Get-FileHash -LiteralPath "$file.part").Hash -ne $sha) { throw "Checksum failed: $uri" }
    Move-Item -Force -LiteralPath "$file.part" -Destination $file
}

# Two simultaneous launches must not partially update the same environment.
$lock = [IO.File]::Open((Join-Path $cache 'setup.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
try {
    $stamp = Join-Path $cache 'requirements.sha256'
    $required = (Get-FileHash requirements-windows.txt).Hash
    if (!(Test-Path $python) -or !(Test-Path $stamp) -or (Get-Content $stamp -Raw).Trim() -ne $required) {
        Write-Host 'Preparing Python 3.11 and Windows dependencies...'
        $archive = Join-Path $cache 'uv-0.8.22.zip'
        Get-Archive 'https://github.com/astral-sh/uv/releases/download/0.8.22/uv-x86_64-pc-windows-msvc.zip' $archive '5049375aa2a5162f132b2c1cb992e25d42d47d934cab8c174dbe6f60973dcc12'
        $uvDir = Join-Path $cache 'uv'
        Expand-Archive -LiteralPath $archive -DestinationPath $uvDir -Force
        $uv = (Get-ChildItem -LiteralPath $uvDir -Recurse -Filter uv.exe | Select-Object -First 1).FullName
        if (!(Test-Path $python)) {
            & $uv venv --managed-python --python 3.11 $envDir
            if ($LASTEXITCODE -ne 0) { throw 'Python environment setup failed.' }
        }
        & $uv pip install --python $python -r requirements-windows.txt
        if ($LASTEXITCODE -ne 0) { throw 'Dependency setup failed.' }
        Set-Content -LiteralPath $stamp -Value $required
    }
    if (!(Test-Path "$engine\pikafish.exe") -or !(Test-Path "$engine\pikafish.nnue")) {
        Write-Host 'Preparing the Pikafish engine and NNUE weights...'
        $archive = Join-Path $cache 'Pikafish.2026-09-06.7z'
        Get-Archive 'https://github.com/official-pikafish/Pikafish/releases/download/Pikafish-2026-09-06/Pikafish.2026-09-06.7z' $archive '41952bbfe2520faceb5902c69e6ab4845cc999841d2b49a95cc1be7867a25e5b'
        & tar.exe -xf $archive -C $cache Pikafish-Windows-x86-64-universal.exe pikafish.nnue
        if ($LASTEXITCODE -ne 0) { throw 'Engine extraction failed.' }
        New-Item -ItemType Directory -Force -Path $engine | Out-Null
        Move-Item -Force -LiteralPath "$cache\pikafish.nnue" -Destination "$engine\pikafish.nnue"
        Move-Item -Force -LiteralPath "$cache\Pikafish-Windows-x86-64-universal.exe" -Destination "$engine\pikafish.exe"
    }
} finally {
    $lock.Dispose()
}
if ($SelfTestReport) {
    & $python -m app.portable_entry --self-test $SelfTestReport
} else {
    & $python -m app.portable_entry
}
exit $LASTEXITCODE
