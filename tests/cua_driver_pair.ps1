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
    function Get-ReleaseSnapshot([string]$directory) {
        try { $item = Get-Item -LiteralPath $directory -Force -ErrorAction Stop }
        catch { throw "Release snapshot cannot read root: $directory ($($_.Exception.Message))" }
        if (-not $item.PSIsContainer) { throw "Release snapshot root is not a directory: $directory" }
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Unexpected release reparse point: $directory" }
        $prefix = $item.FullName.TrimEnd([char[]]'\/') + [IO.Path]::DirectorySeparatorChar
        $pending = New-Object Collections.Stack
        $pending.Push($item.FullName)
        $rows = New-Object 'Collections.Generic.List[object]'
        while ($pending.Count) {
            $current = [string]$pending.Pop()
            foreach ($entry in @(Get-ChildItem -LiteralPath $current -Force -ErrorAction Stop)) {
                if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Unexpected release reparse point: $($entry.FullName)" }
                if (-not $entry.FullName.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) { throw 'Release snapshot escaped root' }
                if ($entry.PSIsContainer) { $pending.Push($entry.FullName); continue }
                $relative = $entry.FullName.Substring($prefix.Length)
                $fileHash = (Get-FileHash -LiteralPath $entry.FullName -Algorithm SHA256 -ErrorAction Stop).Hash
                $rows.Add([pscustomobject]@{ Path = $relative; Hash = $fileHash })
            }
        }
        return $rows | Sort-Object -Property Path -CaseSensitive
    }
    function Assert-ReleaseSnapshot([object[]]$before, [object[]]$after, [string]$label) {
        if ($before.Count -ne $after.Count) { throw "Release file set changed ($label): before=$($before.Path -join ',') after=$($after.Path -join ',')" }
        for ($i = 0; $i -lt $before.Count; $i++) {
            if ($before[$i].Path -cne $after[$i].Path) { throw "Release file set changed ($label): $($before[$i].Path) != $($after[$i].Path)" }
            if ($before[$i].Hash -cne $after[$i].Hash) { throw "Release bytes changed ($label): $($before[$i].Path) $($before[$i].Hash) != $($after[$i].Hash)" }
        }
        foreach ($file in $after) { Write-Host "PACKAGE $label $($file.Path) SHA256=$($file.Hash)" }
    }
    function Expect-SnapshotFailure([scriptblock]$action, [string]$reason) {
        $caught = ''
        try { & $action } catch { $caught = $_.Exception.Message }
        if ($caught -notlike "*$reason*") { throw "Snapshot negative regression missed $reason (got: $caught)" }
        Write-Host "NEGATIVE $reason rejected"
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
    $releaseBefore = @(Get-ReleaseSnapshot (Split-Path (Release-Exe '0.73.7')))
    Publish '0.73.7' '0.73.7'
    Select-Release '0.73.7'
    if ($script:downloads -ne 1) { throw 'Repeat downloaded release' }
    Assert-ReleaseSnapshot $releaseBefore @(Get-ReleaseSnapshot (Split-Path (Release-Exe '0.73.7'))) 'repeat'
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
        $releaseBefore = @(Get-ReleaseSnapshot (Split-Path (Release-Exe '0.73.6')))
        $caught = ''
        try {
            if ($failure -eq 'bad-hash') { Publish '0.73.7' '0.73.7' ('0' * 64) }
            else { Publish '0.73.7' '0.73.8' }
        } catch { $caught = $_.Exception.Message }
        $reason = if ($failure -eq 'bad-hash') { 'SHA256 mismatch' } else { 'Unexpected Driver version' }
        if ($caught -notlike "*$reason*") { throw "Wrong failure: $caught" }
        if ([Convert]::ToBase64String([IO.File]::ReadAllBytes($pointer)) -cne $before) { throw 'Failed publish changed pointer bytes' }
        Assert-ReleaseSnapshot $releaseBefore @(Get-ReleaseSnapshot (Split-Path (Release-Exe '0.73.6'))) $failure
        if (Test-Path -LiteralPath (Release-Exe '0.73.7')) { throw 'Invalid new release was published' }
        Select-Release '0.73.6'
        Write-Host "POINTER $failure before=$beforeHash after=$((Get-FileHash -LiteralPath $pointer).Hash) oldReleaseFiles=$($releaseBefore.Count)"
        Assert-No-Staging
        Assert-Calls
    }

    New-Case 'official-priority'
    Publish '0.73.7' '0.73.7'
    $pointer = Join-Path $script:managed 'current.json'
    [IO.File]::WriteAllText($pointer, '{invalid pointer')
    $pointerHash = (Get-FileHash -LiteralPath $pointer).Hash
    $releaseBefore = @(Get-ReleaseSnapshot (Split-Path (Release-Exe '0.73.7')))
    $official = Join-Path $env:LOCALAPPDATA 'Programs/Cua/cua-driver/bin/cua-driver.exe'
    New-Item -ItemType Directory (Split-Path $official) | Out-Null
    Copy-Item (Join-Path $root '99.1.0.exe') $official
    if ((Resolve-CuaDriver) -ine $official) { throw 'Official executable was not preferred' }
    Expected $official '--version' '99.1.0'
    if ((Get-FileHash -LiteralPath $pointer).Hash -cne $pointerHash) { throw 'Official selection modified managed pointer' }
    Assert-ReleaseSnapshot $releaseBefore @(Get-ReleaseSnapshot (Split-Path (Release-Exe '0.73.7'))) 'official-priority'
    Write-Host "POINTER official-priority unchanged=$pointerHash oldReleaseFiles=$($releaseBefore.Count)"
    Assert-No-Staging
    Assert-Calls

    New-Case 'snapshot-negative'
    Publish '0.73.7' '0.73.7'
    $release = Split-Path (Release-Exe '0.73.7')
    $baseline = @(Get-ReleaseSnapshot $release)
    $dll = Join-Path $release 'cua_driver_sdk.dll'
    $dllBytes = [IO.File]::ReadAllBytes($dll)
    try {
        [IO.File]::WriteAllText($dll, 'changed helper bytes')
        Expect-SnapshotFailure { Assert-ReleaseSnapshot $baseline @(Get-ReleaseSnapshot $release) 'changed-dll' } 'Release bytes changed'
    } finally { [IO.File]::WriteAllBytes($dll, $dllBytes) }
    $added = Join-Path $release 'unexpected.dat'
    try {
        [IO.File]::WriteAllText($added, 'added non-executable')
        Expect-SnapshotFailure { Assert-ReleaseSnapshot $baseline @(Get-ReleaseSnapshot $release) 'added-file' } 'Release file set changed'
    } finally { Remove-Item -LiteralPath $added -Force }
    $license = Join-Path $release 'LICENSE'
    $licenseBytes = [IO.File]::ReadAllBytes($license)
    try {
        Remove-Item -LiteralPath $license -Force
        Expect-SnapshotFailure { Assert-ReleaseSnapshot $baseline @(Get-ReleaseSnapshot $release) 'deleted-file' } 'Release file set changed'
    } finally { [IO.File]::WriteAllBytes($license, $licenseBytes) }
    Expect-SnapshotFailure { Get-ReleaseSnapshot (Join-Path $env:LOCALAPPDATA 'missing-release') } 'Release snapshot cannot read root'
    try {
        function Get-FileHash { throw 'Controlled snapshot read failure' }
        Expect-SnapshotFailure { Get-ReleaseSnapshot $release } 'Controlled snapshot read failure'
    } finally { Remove-Item Function:Get-FileHash }
    $target = Join-Path $env:LOCALAPPDATA 'reparse-target'
    New-Item -ItemType Directory $target | Out-Null
    $link = Join-Path $release 'unexpected-link'
    try {
        New-Item -ItemType Junction -Path $link -Target $target | Out-Null
        Expect-SnapshotFailure { Get-ReleaseSnapshot $release } 'Unexpected release reparse point'
        Expect-SnapshotFailure { Get-ReleaseSnapshot $link } 'Unexpected release reparse point'
    } finally { [IO.Directory]::Delete($link) }
    Assert-ReleaseSnapshot $baseline @(Get-ReleaseSnapshot $release) 'negative-restored'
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
