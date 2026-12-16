param([string]$ProducerRoot, [string]$Locator)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false
$pin = '1fe0e80c62839c52e71c75aba50f6d4bc1106456'
$actualPin = (& git -C $ProducerRoot rev-parse HEAD | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $actualPin -cne $pin) { throw "Wrong producer checkout: $actualPin" }
Write-Host "producer checkout=$actualPin"

function Remove-TemplateComments([string]$text) {
    $clean = [regex]::Replace($text, '(?s)\{\{-?\s*/\*.*?\*/\s*-?\}\}', '')
    if ($clean.Contains('{{') -or $clean.Contains('}}')) { throw 'Unexpected producer template token' }
    return $clean
}
$rejected = $false
try { $null = Remove-TemplateComments 'function X {} {{ .unsafe }}' } catch { $rejected = $true }
if (-not $rejected) { throw 'Template transformation did not fail closed' }
$source = Join-Path $ProducerRoot 'home/.chezmoitemplates/ps1-cua-driver'
. ([scriptblock]::Create((Remove-TemplateComments ([IO.File]::ReadAllText($source)))))
. $Locator
if ((Get-CuaDriverArch) -cne 'x86_64') { throw 'This hosted integration requires native Windows x86_64' }

$root = Join-Path $env:RUNNER_TEMP ('cua-pair-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $root | Out-Null
$script:fixtureRoot = $root
$oldLocal = $env:LOCALAPPDATA
$oldCalls = $env:CUA_PAIR_CALLS
try {
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    foreach ($version in '0.73.6', '0.73.7', '0.73.8', '99.1.0') {
        $code = @'
using System;
using System.Diagnostics;
using System.IO;
public class Fixture {
    public static int Main(string[] args) {
        string exe = Process.GetCurrentProcess().MainModule.FileName;
        File.AppendAllText(Environment.GetEnvironmentVariable("CUA_PAIR_CALLS"), exe + "|" + string.Join(" ", args) + "|@VERSION@\n");
        if (args.Length != 1 || args[0] != "--version") { Console.WriteLine("REFUSED"); return 42; }
        Console.WriteLine("cua-driver @VERSION@");
        return 0;
    }
}
'@
        $cs = Join-Path $root "$version.cs"
        $exe = Join-Path $root "$version.exe"
        [IO.File]::WriteAllText($cs, $code.Replace('@VERSION@', $version))
        & $compiler /nologo /target:exe /platform:x64 "/out:$exe" $cs
        if ($LASTEXITCODE -ne 0) { throw 'Native fixture compilation failed' }
    }
    $payload = [Text.Encoding]::ASCII.GetBytes('controlled fixture archive')
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $hash = ([BitConverter]::ToString($sha.ComputeHash($payload))).Replace('-', '') } finally { $sha.Dispose() }

    function Expected([string]$exe, [string]$argsText, [string]$version) {
        $script:expected.Add(([IO.Path]::GetFullPath($exe) + '|' + $argsText + '|' + $version))
    }
    function Invoke-WebRequest {
        param($Uri, $OutFile, [switch]$UseBasicParsing, $ErrorAction)
        if ($Uri -ne 'https://fixture.invalid/driver.zip') { throw 'Unexpected fixture URL' }
        $script:downloads++
        [IO.File]::WriteAllBytes($OutFile, $payload)
    }
    function Expand-Archive {
        param($LiteralPath, $DestinationPath, $ErrorAction)
        $package = Join-Path $DestinationPath "cua-driver-rs-$script:requested-windows-x86_64"
        New-Item -ItemType Directory -Force $package | Out-Null
        foreach ($name in 'cua-driver.exe', 'cua-driver-uia.exe', 'cua-cursor-theme.exe') {
            Copy-Item (Join-Path $script:fixtureRoot "$script:fixtureVersion.exe") (Join-Path $package $name)
        }
        foreach ($name in 'cua_driver_abi.h', 'cua_driver_node_runtime.node', 'cua_driver_sdk.dll', 'LICENSE', 'THIRD_PARTY_NOTICES.md') {
            [IO.File]::WriteAllText((Join-Path $package $name), 'fixture')
        }
        Expected (Join-Path $package 'cua-driver.exe') '--version' $script:fixtureVersion
    }
    function Get-AuthenticodeSignature {
        param($LiteralPath, $ErrorAction)
        $script:signatures++
        $certificate = New-Object PSObject
        $certificate | Add-Member ScriptMethod GetNameInfo { param($kind, $issuer) 'Cua AI, Inc.' }
        return [pscustomobject]@{ Status = 'Valid'; SignerCertificate = $certificate }
    }
    function New-Case([string]$name) {
        $script:caseName = $name
        $env:LOCALAPPDATA = Join-Path $script:fixtureRoot $name
        New-Item -ItemType Directory $env:LOCALAPPDATA | Out-Null
        $script:managed = Join-Path $env:LOCALAPPDATA 'Programs/Cua/dotfiles-driver'
        $env:CUA_PAIR_CALLS = Join-Path $env:LOCALAPPDATA 'calls.log'
        $script:expected = New-Object 'Collections.Generic.List[string]'
        $script:downloads = 0
        $script:signatures = 0
    }
    function Release-Exe([string]$version) { Join-Path $script:managed "releases/$version-windows-x86_64/cua-driver.exe" }
    function Publish([string]$version, [string]$fixtureVersion, [string]$checksum = $hash) {
        $script:requested = $version
        $script:fixtureVersion = $fixtureVersion
        Install-CuaDriverRelease -root $script:managed -version $version -arch 'x86_64' -url 'https://fixture.invalid/driver.zip' -sha256 $checksum
        Expected (Release-Exe $version) '--version' $fixtureVersion
    }
    function Select-Release([string]$version) {
        $actual = Resolve-CuaDriver
        $want = Release-Exe $version
        if ($actual -ine $want) { throw "Selected wrong executable: $actual" }
        Expected $want '--version' $version
    }
    function Assert-Calls {
        $calls = @([IO.File]::ReadAllLines($env:CUA_PAIR_CALLS))
        if ($calls.Count -ne $script:expected.Count) { throw "Wrong call count: $($calls.Count) != $($script:expected.Count)" }
        for ($i = 0; $i -lt $calls.Count; $i++) {
            if ($calls[$i] -ine $script:expected[$i]) { throw "Wrong native call at index $i" }
        }
        foreach ($line in $calls) { Write-Host "CALL $script:caseName $line" }
        Write-Host "PASS $script:caseName calls=$($calls.Count) downloads=$script:downloads signatures=$script:signatures"
    }
    function Assert-No-Staging {
        if (@(Get-ChildItem -LiteralPath $script:managed -Filter '.stage-*').Count) { throw 'Staging leaked' }
        if (@(Get-ChildItem -LiteralPath $script:managed -Filter '.current-*').Count) { throw 'Pointer staging leaked' }
    }

    New-Case 'fresh-repeat'
    Publish '0.73.7' '0.73.7'
    Select-Release '0.73.7'
    $pointer = Join-Path $script:managed 'current.json'
    $selected = [IO.File]::ReadAllText($pointer) | ConvertFrom-Json
    if ($selected.version -cne '0.73.7' -or $selected.arch -cne 'x86_64' -or @($selected.PSObject.Properties).Count -ne 2) { throw 'Published pointer contract failed' }
    $releaseHash = (Get-FileHash -LiteralPath (Release-Exe '0.73.7')).Hash
    Publish '0.73.7' '0.73.7'
    Select-Release '0.73.7'
    if ($script:downloads -ne 1 -or (Get-FileHash -LiteralPath (Release-Exe '0.73.7')).Hash -cne $releaseHash) { throw 'Repeat rewrote or downloaded release' }
    foreach ($verb in 'serve', 'call') {
        $null = & (Release-Exe '0.73.7') $verb
        if ($LASTEXITCODE -ne 42) { throw "Fixture accepted $verb" }
        Expected (Release-Exe '0.73.7') $verb '0.73.7'
    }
    Assert-No-Staging
    Assert-Calls

    foreach ($failure in 'bad-hash', 'wrong-version') {
        New-Case $failure
        Publish '0.73.6' '0.73.6'
        $pointer = Join-Path $script:managed 'current.json'
        $before = [Convert]::ToBase64String([IO.File]::ReadAllBytes($pointer))
        $beforeHash = (Get-FileHash -LiteralPath $pointer).Hash
        $oldHash = (Get-FileHash -LiteralPath (Release-Exe '0.73.6')).Hash
        $caught = ''
        try {
            if ($failure -eq 'bad-hash') { Publish '0.73.7' '0.73.7' ('0' * 64) }
            else { Publish '0.73.7' '0.73.8' }
        } catch { $caught = $_.Exception.Message }
        $reason = if ($failure -eq 'bad-hash') { 'SHA256 mismatch' } else { 'Unexpected Driver version' }
        if ($caught -notlike "*$reason*") { throw "Wrong failure: $caught" }
        if ([Convert]::ToBase64String([IO.File]::ReadAllBytes($pointer)) -cne $before) { throw 'Failed publish changed pointer bytes' }
        if ((Get-FileHash -LiteralPath (Release-Exe '0.73.6')).Hash -cne $oldHash) { throw 'Failed publish changed old release bytes' }
        if (Test-Path -LiteralPath (Release-Exe '0.73.7')) { throw 'Invalid new release was published' }
        Select-Release '0.73.6'
        Write-Host "POINTER $failure before=$beforeHash after=$((Get-FileHash -LiteralPath $pointer).Hash) oldRelease=$oldHash"
        Assert-No-Staging
        Assert-Calls
    }

    New-Case 'official-priority'
    Publish '0.73.7' '0.73.7'
    $pointer = Join-Path $script:managed 'current.json'
    [IO.File]::WriteAllText($pointer, '{invalid pointer')
    $pointerHash = (Get-FileHash -LiteralPath $pointer).Hash
    $releaseHash = (Get-FileHash -LiteralPath (Release-Exe '0.73.7')).Hash
    $official = Join-Path $env:LOCALAPPDATA 'Programs/Cua/cua-driver/bin/cua-driver.exe'
    New-Item -ItemType Directory (Split-Path $official) | Out-Null
    Copy-Item (Join-Path $root '99.1.0.exe') $official
    if ((Resolve-CuaDriver) -ine $official) { throw 'Official executable was not preferred' }
    Expected $official '--version' '99.1.0'
    if ((Get-FileHash -LiteralPath $pointer).Hash -cne $pointerHash -or (Get-FileHash -LiteralPath (Release-Exe '0.73.7')).Hash -cne $releaseHash) { throw 'Official selection modified managed installation' }
    Write-Host "POINTER official-priority unchanged=$pointerHash oldRelease=$releaseHash"
    Assert-No-Staging
    Assert-Calls
} catch {
    Write-Host "FAIL case=$script:caseName reason=$($_.Exception.Message)"
    if ($env:CUA_PAIR_CALLS -and (Test-Path -LiteralPath $env:CUA_PAIR_CALLS)) { Get-Content -LiteralPath $env:CUA_PAIR_CALLS | ForEach-Object { Write-Host "ACTUAL_CALL $_" } }
    if ($script:expected) { $script:expected | ForEach-Object { Write-Host "EXPECTED_CALL $_" } }
    throw
} finally {
    $env:LOCALAPPDATA = $oldLocal
    $env:CUA_PAIR_CALLS = $oldCalls
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction Stop
}
