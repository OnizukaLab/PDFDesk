param(
    [string] $Version,
    [string] $InnoCompiler = 'ISCC.exe',
    [string] $Python = 'python'
)

$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $appVersion = & $Python -c 'from version import APP_VERSION; print(APP_VERSION)'
    if ($LASTEXITCODE -ne 0 -or -not $appVersion) { throw 'Could not read the PDFDesk version.' }
    if ($Version -and $Version -ne $appVersion) { throw "Update version.py to $Version before building." }
    $Version = $appVersion

    & $Python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Python virtual environment creation failed.' }
    $buildPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    & $buildPython -m pip install -r requirements.txt 'PyInstaller==6.22.3'
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }

    & $buildPython -m unittest discover -v
    if ($LASTEXITCODE -ne 0) { throw 'Tests failed.' }

    & $buildPython -m PyInstaller --noconfirm --onefile --windowed --name PDFDesk --distpath build/app --specpath build --workpath build/pyinstaller editor.py
    if ($LASTEXITCODE -ne 0) { throw 'Executable build failed.' }

    & $InnoCompiler "/DAppVersion=$Version" installer.iss
    if ($LASTEXITCODE -ne 0) { throw 'Installer compilation failed.' }

    Get-Item -LiteralPath "dist\PDFDesk-Setup-$Version-x64.exe"
}
finally {
    Pop-Location
}
