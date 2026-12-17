#Requires -Version 5.1
# Windows 11 x64. Run from the downloaded project with Windows PowerShell.
#   .\Setup-Tara.ps1
#   .\Setup-Tara.ps1 -Python "C:\Python313\python.exe"
#   .\Setup-Tara.ps1 -CheckOnly
# Never starts Tara, enables the microphone, sets sign-in options or downloads AI models.
[CmdletBinding()]
param(
    [string]$Python,
    [switch]$CheckOnly
)
$ErrorActionPreference = 'Stop'
$runtime = Join-Path $PSScriptRoot '.tara-runtime'
$tempFolder = Join-Path $PSScriptRoot '.tmp'
$console = Join-Path $runtime 'Scripts\python.exe'
$desktop = Join-Path $runtime 'Scripts\pythonw.exe'
$packages = @('PySide6-Essentials==6.10.2', 'shiboken6==6.10.2', 'pywin32==312')
$pythonHelp = 'Install standard CPython 3.13 x64 with pip and venv from python.org. If needed, specify -Python with the full path to python.exe.'

function Assert-TaraPython([string]$Exe, [string[]]$Selector, [bool]$Virtual) {
    $probe = "import sys, sysconfig; print(sys.implementation.name, sys.version_info[:2], sysconfig.get_platform(), sys.prefix != sys.base_prefix)"
    $value = & $Exe @Selector -I -B -c $probe
    if ($LASTEXITCODE -ne 0 -or $value -cne "cpython (3, 13) win-amd64 $Virtual") {
        throw $pythonHelp
    }
}

function Test-TaraSpeech {
    try {
        Add-Type -AssemblyName System.Speech
        $english = @([System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() |
            Where-Object { $_.Culture.TwoLetterISOLanguageName -eq 'en' })
        if ($english.Count) {
            Write-Host 'An offline Windows English speech recognizer is available.'
            return
        }
    } catch {}
    Write-Warning 'Voice needs offline English speech recognition. In Windows Settings, open Time & language > Language & region, then install Speech for an English language. Run this script again in Windows PowerShell.'
}

if ($env:OS -ne 'Windows_NT' -or ![Environment]::Is64BitOperatingSystem) {
    throw 'This setup is for Windows 11 x64.'
}
foreach ($required in @('Start Tara.cmd','Tara\app\window.py','Tara\app\recognize.ps1','Tara\app\engine.py')) {
    if (!(Test-Path -LiteralPath (Join-Path $PSScriptRoot $required) -PathType Leaf)) {
        throw 'Extract the complete Tara source tree first. Keep Setup-Tara.ps1 beside Start Tara.cmd.'
    }
}
foreach ($dir in @($runtime,$tempFolder)) {
    if (Test-Path -LiteralPath $dir) {
        $item = Get-Item -LiteralPath $dir -Force
        if (!$item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'The local runtime and temporary folders must be ordinary project folders.'
        }
    }
}

if (!(Test-Path -LiteralPath $runtime)) {
    if ($CheckOnly) { throw 'The desktop environment is missing. Run Setup-Tara.ps1 without -CheckOnly first.' }
    $selector = @()
    if ($Python) {
        if (!(Test-Path -LiteralPath $Python -PathType Leaf)) { throw $pythonHelp }
        $base = (Get-Item -LiteralPath $Python).FullName
    } else {
        $launcher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($launcher) {
            $base = $launcher.Source
            $selector = @('-3.13')
        } else {
            $base = (Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
            if (!$base -or $base -like '*\Microsoft\WindowsApps\python.exe') { throw $pythonHelp }
        }
    }
    Assert-TaraPython -Exe $base -Selector $selector -Virtual $false
    Write-Host 'Creating the isolated desktop environment in .tara-runtime ...'
    & $base @selector -I -B -m venv $runtime
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the local Python environment. Choose a writable project folder.' }
}
foreach ($file in @($console,$desktop,(Join-Path $runtime 'pyvenv.cfg'))) {
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) {
        throw 'The existing .tara-runtime is incomplete. Keep it intact and extract the source into a fresh folder.'
    }
}
Assert-TaraPython -Exe $console -Selector @() -Virtual $true
if (!$CheckOnly) {
    [void][IO.Directory]::CreateDirectory($tempFolder)
    Write-Host 'Installing pinned desktop packages from PyPI. No model downloads.'
    & $console -I -B -m pip --isolated --disable-pip-version-check --no-input install --index-url https://pypi.org/simple --only-binary=:all: --no-deps @packages
    if ($LASTEXITCODE -ne 0) { throw 'Package setup failed. Check access to PyPI and rerun setup.' }
}
if (!(Test-Path -LiteralPath $tempFolder -PathType Container)) {
    throw 'Missing .tmp folder. Run Setup-Tara.ps1 without -CheckOnly.'
}
$verify = "import sys, importlib.metadata as m; from PySide6 import QtCore, QtGui, QtWidgets; import pythoncom; from win32com.shell import shell; sys.exit(any(m.version(x.split('==')[0]) != x.split('==')[1] for x in sys.argv[1:]))"
& $console -I -B -c $verify @packages
if ($LASTEXITCODE -ne 0) { throw 'Desktop package verification failed. Run setup again with Python 3.13 x64.' }
Test-TaraSpeech
Write-Host 'Desktop runtime verified. Double-click Start Tara.cmd to open Tara.'
Write-Host 'Voice also needs microphone access for desktop apps in Windows Privacy & security settings.'
Write-Host 'The separate Freefall, Whisper and local AI environments are optional and have not been installed by this script.'
