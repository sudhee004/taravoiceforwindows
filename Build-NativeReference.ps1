# Build the native Freefall reference offline using the project-local Windows GNU toolchain.
# Runs simulated tests only. No real desktop capture, microphone or input.
[CmdletBinding()]
param([switch]$Tara)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$clients = Join-Path $root 'freefall\clients'
$rust = Join-Path $root '.tools\rust'
$targetBin = Join-Path $rust 'lib\rustlib\x86_64-pc-windows-gnu\bin'
$cargo = Join-Path $rust 'bin\cargo.exe'
$assembler = Join-Path $targetBin 'self-contained'
$proofPath = Join-Path $root '.tools\gnu-assembler\verified-files.json'
$python = Join-Path $root '.venv\Scripts\python.exe'
$target = if ($Tara) { Join-Path $root 'freefall\.build-tara' } else { Join-Path $root '.build-local' }
$settings = @{
    CARGO_HOME=(Join-Path $root '.tools\offline-cargo')
    CARGO_TARGET_DIR=$target
    TMP=(Join-Path $root '.tmp')
    TEMP=(Join-Path $root '.tmp')
    PATH="$rust\bin;$targetBin;$assembler;$env:PATH"
    CARGO_BUILD_JOBS='3'
    CARGO_PROFILE_DEV_DEBUG='0'
    FREEFALL_PYTHON=$python
    FREEFALL_WINDOWS_E2E=$null
    PYTHONDONTWRITEBYTECODE='1'
    PYTHONNOUSERSITE='1'
    PYTHONPATH=$null
    CARGO_NET_OFFLINE='true'
}
foreach ($required in @($cargo,$proofPath,$python,"$clients\Cargo.lock","$clients\scripts\fake_brain.py")) {
    if (!(Test-Path -LiteralPath $required -PathType Leaf)) { throw "Missing prerequisite $required" }
}
$proof=Get-Content -Raw -LiteralPath $proofPath | ConvertFrom-Json
foreach ($file in @('as.exe','libz-1.dll','libintl-8.dll','libiconv-2.dll','libzstd.dll')) {
    if ((Get-FileHash -LiteralPath "$assembler\$file" -Algorithm SHA256).Hash -ne $proof.files.$file[1]) {
        throw "Project-local assembler verification failed for $file"
    }
}
$saved = @{}
Push-Location -LiteralPath $clients
try {
    foreach ($key in $settings.Keys) {
        $saved[$key]=[Environment]::GetEnvironmentVariable($key,'Process')
        [Environment]::SetEnvironmentVariable($key,$settings[$key],'Process')
    }
    & $cargo test --offline --locked -p freefall-windows -p freefall-client-core -p freefall-protocol --lib --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Offline library tests failed.' }
    & $cargo build --offline --locked -p freefall-windows --bin freefall-windows
    if ($LASTEXITCODE -ne 0) { throw 'Windows reference build failed.' }
    & $cargo test --offline --locked -p freefall-client-core --test spec --test session_fake --test brain_e2e --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Simulated client tests failed.' }
    & $cargo test --offline --locked -p freefall-protocol --test spec --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Protocol tests failed.' }
    & $cargo test --offline --locked -p freefall-windows --test brain_platform --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Simulated Windows platform test failed.' }
    $smoke = @'
import concurrent.futures, os, pathlib, re, subprocess, sys, tempfile
client = pathlib.Path(os.environ["CARGO_TARGET_DIR"]) / "debug" / "freefall-windows.exe"
with tempfile.TemporaryDirectory(dir=os.environ["TMP"],prefix="tara-fake-") as data:
    brain = subprocess.Popen([sys.executable,"-I","-B","scripts/fake_brain.py","--data-dir",data],
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    pool = concurrent.futures.ThreadPoolExecutor(1)
    try:
        port = pool.submit(brain.stdout.readline).result(timeout=25).strip()
        if not re.fullmatch(r"PORT \d+",port):
            raise RuntimeError("Local simulated brain failed to start.")
        server = "ws://127.0.0.1:"+port.split()[1]+"/v1/session"
        result = subprocess.run([str(client),"--fake","--mode","dry-run","--brain",server,
            "--seconds","20","--text","zoom in"], capture_output=True,text=True,timeout=35)
        if result.returncode or not result.stdout.strip():
            raise RuntimeError(result.stderr.strip() or "Fake client returned no dry-run result.")
        print("Simulated Windows command completed through the loopback test server.")
        print(result.stdout.strip()[:750])
    finally:
        brain.stdin.close()
        try:
            brain.wait(timeout=6)
        except subprocess.TimeoutExpired:
            brain.terminate()
            brain.wait(timeout=6)
        pool.shutdown(wait=False)
'@
    $smoke | & $python -I -B -
    if ($LASTEXITCODE -ne 0) { throw 'Simulated executable test failed.' }
    if ($Tara) {
        & $python -I -B windows\tests\tara_stdio_smoke.py
        if ($LASTEXITCODE -ne 0) { throw "Tara consent and stop smoke tests failed." }
    }
    Write-Output "Native reference built at $env:CARGO_TARGET_DIR\debug\freefall-windows.exe"
} finally {
    Pop-Location
    foreach ($key in $saved.Keys) { [Environment]::SetEnvironmentVariable($key,$saved[$key],'Process') }
}
