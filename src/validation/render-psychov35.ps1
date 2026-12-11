[CmdletBinding()]
param(
    [ValidateSet('hdr10', 'scrgb')]
    [string] $Mode = 'hdr10',
    [ValidateRange(200, 4000)]
    [float] $PeakNits = 700,
    [ValidateRange(80, 500)]
    [float] $ScenePaperWhite,
    [ValidateRange(0.001, 4)]
    [float] $BackgroundAnchor,
    [string] $Capture,
    [string] $BuildOnly,
    [switch] $NoPreview
)

$ErrorActionPreference = 'Stop'
$dxc = $env:DXC
if (!$dxc) {
    $dxcCommand = Get-Command dxc.exe -ErrorAction SilentlyContinue
    if ($dxcCommand) {
        $dxc = $dxcCommand.Source
    } else {
        $dxc = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\dxc.exe" |
            Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
    }
}
if (!$dxc) { throw 'Install a Windows SDK with DXC or set DXC to dxc.exe.' }

$compileCommand = 'cl.exe'
$loadVisualStudio = ''
if (!(Get-Command cl.exe -ErrorAction SilentlyContinue)) {
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    $visualStudio = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (!$visualStudio) { throw 'Install the x64 Visual C++ build tools or use their developer shell.' }
    $loadVisualStudio = "call `"$visualStudio\VC\Auxiliary\Build\vcvars64.bat`" >nul`r`nif errorlevel 1 exit /b %errorlevel%`r`n"
}

$build = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString())
if ($BuildOnly) { $build = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($BuildOnly) }
if ($Capture) { $Capture = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Capture) }
$source = Join-Path $PSScriptRoot 'psychov35_render.cpp'
$sourceRoot = Split-Path $PSScriptRoot -Parent
$patches = Join-Path $PSScriptRoot 'psychov35_patches.hlsl'
$encoderSource = Join-Path $PSScriptRoot '..\hdr_shaders\6c948c6e56430fb7_renodx.pixel.hlsl'
$commands = $loadVisualStudio + "$compileCommand /nologo /W4 /EHsc /std:c++20 /O2 /MT /utf-8 /I`"$sourceRoot\include\imgui`" /I`"$sourceRoot\include\reshade`" `"$source`" /Fe:render.exe /link d3d12.lib d3d11.lib dxgi.lib user32.lib gdi32.lib"
New-Item -ItemType Directory -Path $build | Out-Null
Push-Location $build
try {
    Set-Content -Encoding Ascii -LiteralPath 'compile.cmd' -Value ("@echo off`r`n" + $commands)
    $compileOutput = & cmd.exe /d /c compile.cmd
    if ($LASTEXITCODE) { throw ($compileOutput -join "`n") }
    & $dxc -enable-16bit-types -T vs_6_6 -E vs_patch -O3 -Fo vs.dxil $patches
    if ($LASTEXITCODE) { throw 'Compile patch vertex shader.' }
    & $dxc -enable-16bit-types -T ps_6_6 -E ps_patch -O3 -Fo ps.dxil $patches
    if ($LASTEXITCODE) { throw 'Compile patch mapper.' }
    & $dxc -enable-16bit-types -T ps_6_6 -E main -O3 -Fo encoder.dxil $encoderSource
    if ($LASTEXITCODE) { throw 'Compile output encoder.' }
    if ($BuildOnly) {
        Write-Output $build
        return
    }
    $invariant = [Globalization.CultureInfo]::InvariantCulture
    $options = @()
    if ($NoPreview) { $options += '--no-preview' }
    if ($Capture) { $options += "--capture=$Capture" }
    $paper = if ($PSBoundParameters.ContainsKey('ScenePaperWhite')) { $ScenePaperWhite.ToString($invariant) } else { 'preset' }
    $anchor = if ($PSBoundParameters.ContainsKey('BackgroundAnchor')) { $BackgroundAnchor.ToString($invariant) } else { 'preset' }
    $settings = @($PeakNits.ToString($invariant), $paper, $anchor)
    & .\render.exe vs.dxil ps.dxil encoder.dxil @settings $Mode @options
    if ($LASTEXITCODE) { throw 'Render PsychoV35 patches.' }
} finally {
    $buildFiles = @('compile.cmd', 'psychov35_render.obj', 'render.exp', 'render.lib')
    if (!$BuildOnly) { $buildFiles += 'render.exe','vs.dxil','ps.dxil','encoder.dxil' }
    foreach ($file in $buildFiles) {
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file }
    }
    Pop-Location
    if (!$BuildOnly) { [IO.Directory]::Delete($build) }
}
