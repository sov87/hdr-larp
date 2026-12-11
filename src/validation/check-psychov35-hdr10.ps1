[CmdletBinding()]
param (
    [Parameter(Mandatory)]
    [string] $Capture,
    [ValidateRange(200, 4000)]
    [double] $PeakNits = 700,
    [ValidateRange(80, 500)]
    [double] $ScenePaperWhite = 203,
    [ValidateRange(0.001, 4)]
    [double] $BackgroundAnchor = 0.18
)

$ErrorActionPreference = 'Stop'
$invariant = [Globalization.CultureInfo]::InvariantCulture
$rows = @(Import-Csv -LiteralPath $Capture)
$stockAnchor = $BackgroundAnchor -eq 0.18
$referenceCalibration = $PeakNits -eq 700 -and $ScenePaperWhite -eq 203 -and $stockAnchor

function Get-PqNits([double] $code) {
    $linear = [Math]::Pow($code / 1023, 32.0 / 2523)
    $ratio = [Math]::Max($linear - 3424.0 / 4096, 0) / (2413.0 / 128 - $linear * 2392.0 / 128)
    return 10000 * [Math]::Pow($ratio, 16384.0 / 2610)
}

function New-NeutralPatch([string] $Kind, [double] $InputValue) {
    @{ Kind = $Kind; RGB = @($InputValue, $InputValue, $InputValue) }
}

$nearBlackInputs = @(
    foreach ($step in 0..96) { 1e-6 * [Math]::Pow(2, $step / 8.0) }
    foreach ($step in 70..1100) { $step * 1e-6 }
)
$expected = @(
    New-NeutralPatch 'black' 0
    foreach ($value in ($nearBlackInputs | Sort-Object)) { New-NeutralPatch 'near_black' $value }
    @{ Kind = 'neutral_gray'; RGB = @(0.18, 0.18, 0.18); PQ = @(420, 420, 420) }
    @{ Kind = 'diffuse_white'; RGB = @(1, 1, 1); PQ = @(613, 613, 613) }
    @{ Kind = 'red'; RGB = @(1, 0, 0); PQ = @(560, 310, 4) }
    @{ Kind = 'green'; RGB = @(0, 1, 0); PQ = @(497, 607, 338) }
    @{ Kind = 'blue'; RGB = @(0, 0, 1); PQ = @(310, 0, 598) }
    @{ Kind = 'yellow'; RGB = @(1, 1, 0); PQ = @(609, 614, 356) }
    @{ Kind = 'magenta'; RGB = @(1, 0, 1); PQ = @(572, 318, 604) }
    @{ Kind = 'cyan'; RGB = @(0, 1, 1); PQ = @(518, 606, 612) }
    foreach ($step in 0..12) { New-NeutralPatch 'highlight' (2 * [Math]::Pow(2, $step / 2.0)) }
)
if ($rows.Count -ne $expected.Count) {
    throw "HDR10 patch count was $($rows.Count), expected $($expected.Count)."
}

$previous = 0
$resolvedDarkCodes = [Collections.Generic.HashSet[int]]::new()
for ($index = 0; $index -lt $rows.Count; $index++) {
    $patch = $rows[$index]
    $target = $expected[$index]
    if ($patch.kind -cne $target.Kind) { throw "Expected $($target.Kind) patch at row $($index + 1)." }
    $codes = @(
        $channelIndex = 0
        foreach ($channel in 'r', 'g', 'b') {
            $input = 0.0
            $inputParsed = [double]::TryParse($patch."input_$channel", [Globalization.NumberStyles]::Float, $invariant, [ref] $input)
            $referenceInput = $target.RGB[$channelIndex]
            if (!$inputParsed -or [double]::IsNaN($input) -or
                [Math]::Abs($input - $referenceInput) -gt $referenceInput * 1e-6) {
                throw "Unexpected input for $($target.Kind) at row $($index + 1)."
            }
            $ap1 = 0.0
            $ap1Parsed = [double]::TryParse($patch."ap1_$channel", [Globalization.NumberStyles]::Float, $invariant, [ref] $ap1)
            if (!$ap1Parsed -or [double]::IsNaN($ap1) -or [double]::IsInfinity($ap1)) {
                throw "Nonfinite mapped AP1 for $($patch.kind) at $($patch.input_r)."
            }
            $code = 0
            $codeParsed = [int]::TryParse($patch."encoded_$channel", [Globalization.NumberStyles]::None, $invariant, [ref] $code)
            if (!$codeParsed -or $code -lt 0 -or $code -gt 1023) {
                throw "Invalid 10-bit PQ code for $($patch.kind), channel $channel at row $($index + 1)."
            }
            # Allow one code between the reference capture and a new quantized result.
            if ($referenceCalibration -and $target.PQ -and [Math]::Abs($code - $target.PQ[$channelIndex]) -gt 1) {
                throw "Preset PQ target for $($patch.kind), channel $channel was $($target.PQ[$channelIndex]) +/- 1, got $code."
            }
            $code
            $channelIndex++
        }
    )
    if ($patch.kind -eq 'black' -and ($codes | Where-Object { $_ -ne 0 })) {
        throw 'Exact black must render as HDR10 black.'
    }
    if ($patch.kind -ne 'near_black' -and $patch.kind -ne 'highlight') { continue }
    $code = $codes[0]
    if ($code -ne $codes[1] -or $code -ne $codes[2]) {
        throw "Neutral patch has different RGB codes at $($patch.input_r)."
    }
    if ($code -lt $previous) { throw "Neutral luminance reverses at $($patch.input_r)." }
    $previous = $code
    $input = [double]::Parse($patch.input_r, $invariant)
    if ($patch.kind -eq 'near_black' -and $input -ge 0.0001 -and $input -lt 0.0002 -and $code -gt 0) {
        [void] $resolvedDarkCodes.Add($code)
    }
}
if ($stockAnchor -and $resolvedDarkCodes.Count -lt 2) {
    throw 'HDR10 collapsed the distinguishable near-black test range at the stock anchor.'
}

$brightest = Get-PqNits $previous
# Allow the D3D12 float-to-UNORM tolerance of 0.6 code at the peak ceiling.
if ($brightest -lt (0.98 * $PeakNits) -or (Get-PqNits ($previous - 0.6)) -gt $PeakNits) {
    throw "Brightest test highlight decoded to $brightest nits with $PeakNits nits configured."
}

$presetTargets = if ($referenceCalibration) { ', matching gray, diffuse white and saturated color targets' } else { '' }
"PASS: $($rows.Count) patches, exact black, $($resolvedDarkCodes.Count) nonblack PQ codes between 0.0001 and 0.0002, ordered neutral ramps$presetTargets, $([Math]::Round($brightest, 2)) nit highlight."
