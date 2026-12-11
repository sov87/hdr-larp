import argparse
import csv
import math
import struct
import sys


# Linear BT.709 (the scRGB primaries) to linear BT.2020, both D65.
BT709_TO_BT2020 = (
    (0.6274038959, 0.3292830384, 0.0433130657),
    (0.0690972894, 0.9195403951, 0.0113623155),
    (0.0163914389, 0.0880133079, 0.8955952532),
)
BT2020_LUMINANCE = (0.2627002120, 0.6779980715, 0.0593017165)
UNORM_TOLERANCE = 0.6  # D3D12_FLOAT32_TO_INTEGER_TOLERANCE_IN_ULP, in code values.


def pq_nits(code):
    power = (code / 1023) ** (32 / 2523)
    linear = max(power - 3424 / 4096, 0) / (2413 / 128 - power * 2392 / 128)
    return 10000 * linear ** (16384 / 2610)


def rgb(row, field):
    values = tuple(float(row[f'{field}_{channel}']) for channel in 'rgb')
    if not all(map(math.isfinite, values)):
        raise ValueError(f'Nonfinite {field} values')
    return values


def read_capture(path):
    with open(path, encoding='utf-8-sig', newline='') as capture:
        reader = csv.DictReader(capture)
        required = {'kind', *(f'{field}_{channel}' for field in ('input', 'ap1', 'encoded') for channel in 'rgb')}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError(f'Invalid capture columns: {path}')
        rows = list(reader)
    if not rows:
        raise ValueError(f'Empty capture: {path}')
    return rows


def half_bounds(value):
    # The capture prints nine digits, enough to recover the exact binary16 sample.
    bits = int.from_bytes(struct.pack('>e', abs(value)), 'big')
    magnitude = struct.unpack('>e', bits.to_bytes(2, 'big'))[0]
    if not math.isclose(abs(value), magnitude, rel_tol=5e-9):
        raise ValueError(f'scRGB value is not a captured FP16 sample: {value}')
    # Direct3D converts to the lower precision float render target toward zero.
    step = 2.0 ** max(-24, (bits >> 10) - 25)
    upper = magnitude + step
    if value == 0:
        return -upper, upper
    return (-upper, -magnitude) if value < 0 else (magnitude, upper)


def weighted_sum(weights, values):
    return math.fsum(weight * value for weight, value in zip(weights, values))


def compare(hdr10, scrgb, peak):
    if len(hdr10) != len(scrgb):
        raise ValueError('Captures have different patch counts')

    black_count = 0
    brightest_hdr10 = brightest_hdr10_min = brightest_scrgb = brightest_scrgb_min = 0.0
    max_luminance_delta = previous_scrgb_min = 0.0
    for line, (hdr_patch, sc_patch) in enumerate(zip(hdr10, scrgb), start=2):
        kind = hdr_patch['kind']
        try:
            if kind != sc_patch['kind'] or rgb(hdr_patch, 'input') != rgb(sc_patch, 'input'):
                raise ValueError('Captures have different patch inputs or order')
            if rgb(hdr_patch, 'ap1') != rgb(sc_patch, 'ap1'):
                raise ValueError('Captures disagree before output encoding, check calibration')
            codes = rgb(hdr_patch, 'encoded')
            if not all(code.is_integer() and 0 <= code <= 1023 for code in codes):
                raise ValueError('HDR10 values must be 10-bit PQ codes')
            scrgb_values = rgb(sc_patch, 'encoded')
            if kind == 'black':
                black_count += 1
                if any(codes) or any(scrgb_values):
                    raise ValueError('Exact black must decode to black in both formats')

            scrgb_min, scrgb_max = zip(*(half_bounds(value) for value in scrgb_values))
            hdr10_nits = tuple(map(pq_nits, codes))
            scrgb_nits = tuple(80 * weighted_sum(row, scrgb_values) for row in BT709_TO_BT2020)
            scrgb_nits_min = tuple(80 * weighted_sum(row, scrgb_min) for row in BT709_TO_BT2020)
            scrgb_nits_max = tuple(80 * weighted_sum(row, scrgb_max) for row in BT709_TO_BT2020)
            hdr10_nits_min = tuple(pq_nits(max(0, code - UNORM_TOLERANCE)) for code in codes)
            hdr10_nits_max = tuple(pq_nits(min(1023, code + UNORM_TOLERANCE)) for code in codes)
            bounds = zip('RGB', hdr10_nits_min, hdr10_nits_max, scrgb_nits_min, scrgb_nits_max)
            for channel, pq_min, pq_max, actual_min, actual_max in bounds:
                # PQ cannot encode negative BT.2020 channels. Keep signed scRGB for Y below.
                if pq_min > max(0, actual_max) or max(0, actual_min) > pq_max:
                    raise ValueError(f'BT.2020 {channel} differs beyond output precision')

            hdr_luminance = weighted_sum(BT2020_LUMINANCE, hdr10_nits)
            sc_luminance = weighted_sum(BT2020_LUMINANCE, scrgb_nits)
            sc_luminance_min = weighted_sum(BT2020_LUMINANCE, scrgb_nits_min)
            max_luminance_delta = max(max_luminance_delta, abs(hdr_luminance - sc_luminance))
            if kind in ('near_black', 'highlight'):
                if weighted_sum(BT2020_LUMINANCE, scrgb_nits_max) < previous_scrgb_min:
                    raise ValueError('scRGB neutral luminance reverses beyond output precision')
                previous_scrgb_min = max(previous_scrgb_min, sc_luminance_min)
            if kind == 'highlight':
                brightest_hdr10 = max(brightest_hdr10, hdr_luminance)
                brightest_hdr10_min = max(brightest_hdr10_min, weighted_sum(BT2020_LUMINANCE, hdr10_nits_min))
                brightest_scrgb = max(brightest_scrgb, sc_luminance)
                brightest_scrgb_min = max(brightest_scrgb_min, sc_luminance_min)
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise ValueError(f'Row {line} ({kind}): {error}') from error

    if black_count != 1:
        raise ValueError('Expected exactly one black patch')
    if min(brightest_hdr10, brightest_scrgb) < 0.98 * peak or max(brightest_hdr10_min, brightest_scrgb_min) > peak:
        raise ValueError(f'Brightest neutral highlights ({brightest_hdr10:.2f}, {brightest_scrgb:.2f} nits) '
                         f'must approach the configured {peak:g}-nit Display peak')
    print(f'PASS: {len(hdr10)} paired patches agree within output precision. '
          f'Highlights reached {brightest_hdr10:.2f} nit HDR10 and {brightest_scrgb:.2f} nit scRGB. '
          f'Maximum decoded luminance difference: {max_luminance_delta:.3f} nits.')


def main():
    parser = argparse.ArgumentParser(description='Compare PsychoV35 HDR10 and scRGB render-target captures.')
    parser.add_argument('hdr10', help='CSV from the HDR10 render')
    parser.add_argument('scrgb', help='CSV from the matching scRGB render')
    parser.add_argument('--peak-nits', type=float, default=700, help='Display peak used in both captures')
    args = parser.parse_args()
    if not math.isfinite(args.peak_nits) or args.peak_nits <= 0:
        parser.error('--peak-nits must be finite and positive')
    try:
        compare(read_capture(args.hdr10), read_capture(args.scrgb), args.peak_nits)
    except (OSError, ValueError) as error:
        print(f'FAIL: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
