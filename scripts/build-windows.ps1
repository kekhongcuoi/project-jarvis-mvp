param([switch]$WithVoice)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$desktop = Join-Path $project 'apps/desktop'
$native = Join-Path $desktop 'src-tauri'
$python = Join-Path $project '.venv/Scripts/python.exe'

function Assert-NativeSuccess {
    param([string]$Step)
    if ($LASTEXITCODE -ne 0) { throw "$Step failed with exit code $LASTEXITCODE." }
}

Push-Location $project
try {
    if (-not (Test-Path $python)) {
        py -3.11 -m venv .venv
        Assert-NativeSuccess 'Python virtual environment'
    }
    $dependencies = 'requirements.txt'
    $voiceOptions = @()
    if ($WithVoice) {
        $env:JARVIS_TEST_VOICE_RUNTIME = '1'
        $dependencies = 'requirements-voice.txt'
        $voiceOptions = @('--collect-all', 'faster_whisper', '--collect-all', 'ctranslate2', '--collect-all', 'av')
    }

    & $python -m pip install -r $dependencies -r requirements-computer-use.txt 'pyinstaller>=6.14,<7'
    Assert-NativeSuccess 'Backend build dependencies'
    & $python -c "from comtypes.client import GetModule; GetModule('UIAutomationCore.dll')"
    Assert-NativeSuccess 'Windows UI Automation bindings'
    & $python scripts/prepare-desktop.py
    Assert-NativeSuccess 'Desktop icon'

    $target = Join-Path $native 'resources'
    & $python -m PyInstaller --noconfirm --onedir --console --name jarvis-backend --paths $project --hidden-import comtypes.gen.UIAutomationClient --add-data ("{0}:config" -f (Join-Path $project "config")) --distpath $target --workpath .packaging/work --specpath .packaging @voiceOptions scripts/desktop-backend.py
    Assert-NativeSuccess 'Bundling Python backend'
    $env:JARVIS_TEST_PACKAGED_BACKEND = Join-Path $target 'jarvis-backend/jarvis-backend.exe'
    try {
        & $python -m unittest discover -s tests -p test_desktop.py -k BackendProcessTests
        Assert-NativeSuccess 'Packaged backend smoke test'
    } finally {
        Remove-Item Env:JARVIS_TEST_PACKAGED_BACKEND
        Remove-Item Env:JARVIS_TEST_VOICE_RUNTIME -ErrorAction SilentlyContinue
    }

    $config = @{ bundle = @{ resources = @{ 'resources/jarvis-backend/' = 'backend/' } } } | ConvertTo-Json -Depth 4
    $configPath = Join-Path $native 'tauri.package.json'
    [IO.File]::WriteAllText($configPath, $config, [Text.UTF8Encoding]::new($false))
    Push-Location $desktop
    try {
        npm ci --no-audit --no-fund
        Assert-NativeSuccess 'Frontend dependencies'
        npm run tauri -- build --bundles nsis --config $configPath
        Assert-NativeSuccess 'Tauri Windows installer'
    } finally {
        Pop-Location
    }
} finally {
    Pop-Location
}
