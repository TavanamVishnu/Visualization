"""Exposure scoring and gap handling, against V5.jsx / README 3.1.

The score weights are the numbers the README table publishes, so they are
hand-computed here rather than read back out of the implementation.
"""
import math

import pytest

from shue import magnetopause_r0
from views.orbital import GAP_SEARCH_HOURS, build_frame, level, row_valid

# A fully usable hour. ae_norm/imf_norm/speed_norm/density_norm/bz_norm are
# the robust-percentile-scaled columns the scores are defined over.
GOOD = dict(bz_gsm_nT=-5.0, pdyn_computed_nPa=5.0, ae_index_nT=400.0,
            dst_omni=-100.0, kp=6.0, flow_speed_kms=600.0, proton_density_ncc=8.0,
            ae_norm=0.4, imf_norm=0.6, speed_norm=0.5, density_norm=0.3, bz_norm=0.25)

BAD = dict(bz_gsm_nT=None, pdyn_computed_nPa=None, ae_index_nT=None,
           dst_omni=None, kp=None, flow_speed_kms=None, proton_density_ncc=None,
           ae_norm=None, imf_norm=None, speed_norm=None, density_norm=None,
           bz_norm=None)


def day(hours: dict | None = None):
    """A 24-hour day of unusable rows, with the given hours overridden."""
    d = {h: dict(BAD, datetime=f'2003-10-29T{h:02d}:00:00') for h in range(24)}
    for h, row in (hours or {}).items():
        d[h] = dict(row, datetime=f'2003-10-29T{h:02d}:00:00')
    return d


def test_row_valid_requires_bz_positive_pdyn_and_ae():
    assert row_valid(GOOD)
    assert not row_valid(None)
    assert not row_valid(dict(GOOD, bz_gsm_nT=None))
    assert not row_valid(dict(GOOD, pdyn_computed_nPa=0.0)), 'Pdyn must be > 0'
    assert not row_valid(dict(GOOD, pdyn_computed_nPa=float('nan')))
    assert not row_valid(dict(GOOD, ae_norm=None))


def test_exposure_scores_match_the_published_weights():
    f = build_frame(day({12: GOOD}), 12)
    assert not f['noData'] and not f['fallback']

    r0 = magnetopause_r0(-5.0, 5.0)
    mp = min(1.0, max(0.0, (9 - r0) / 2.4))
    s = f['scores']

    # GEO   0.55*mpFactor + 0.30*ae_n + 0.15*imf_n
    assert s['GEO'] == pytest.approx(0.55 * mp + 0.30 * 0.4 + 0.15 * 0.6)
    # MEO   0.45*clamp(-Dst/250) + 0.35*ae_n + 0.20*speed_n
    #       -(-100)/250 = 0.4  ->  0.18 + 0.14 + 0.10
    assert s['MEO'] == pytest.approx(0.42)
    # LEO   0.45*ae_n + 0.35*(Kp/9) + 0.20*density_n
    #       0.18 + 0.35*(6/9) + 0.06
    assert s['LEO'] == pytest.approx(0.18 + 0.35 * 6 / 9 + 0.06)
    # Polar 0.50*ae_n + 0.30*(1 - bz_n) + 0.20*speed_n
    #       0.20 + 0.225 + 0.10
    assert s['Polar'] == pytest.approx(0.525)


def test_mp_factor_clamps_at_one_for_a_crushed_magnetopause():
    # Bz -20 nT, Pdyn 10 nPa gives r0 = 6.32 Re, so (9 - r0)/2.4 > 1.
    crushed = dict(GOOD, bz_gsm_nT=-20.0, pdyn_computed_nPa=10.0,
                   ae_norm=0.0, imf_norm=0.0)
    f = build_frame(day({0: crushed}), 0)
    assert f['mp']['r0'] < 6.6107, 'should be inside GEO'
    assert f['scores']['GEO'] == pytest.approx(0.55), 'mpFactor should clamp to 1'


def test_level_thresholds():
    assert level(0.0) == 'safe'
    assert level(0.3399) == 'safe'
    assert level(0.34) == 'warn'          # safe < 0.34 <= elevated
    assert level(0.6199) == 'warn'
    assert level(0.62) == 'danger'        # elevated < 0.62 <= danger
    assert level(1.0) == 'danger'


def test_gap_falls_back_to_the_nearest_valid_hour():
    f = build_frame(day({9: GOOD}), 12)   # 12 unusable, 9 is 3 h earlier
    assert f['fallback'] is True
    assert f['usedHour'] == 9
    assert not f['noData']


def test_gap_prefers_the_earlier_hour_at_equal_distance():
    # V5 checked simHour - d before simHour + d, so the earlier hour wins.
    f = build_frame(day({10: dict(GOOD, kp=1.0), 14: dict(GOOD, kp=9.0)}), 12)
    assert f['usedHour'] == 10
    assert f['row']['kp'] == 1.0


def test_gap_search_stops_after_six_hours():
    assert GAP_SEARCH_HOURS == 6
    f = build_frame(day({5: GOOD}), 12)   # 7 h away — out of reach
    assert f['noData'] is True
    assert f['scores'] is None


def test_no_data_draws_the_default_boundary():
    f = build_frame(day(), 12)
    assert f['noData'] is True
    assert f['row'] is None
    # Bz 0 nT, Pdyn 2 nPa — the documented dashed default.
    assert f['mp']['r0'] == pytest.approx(magnetopause_r0(0, 2))


def test_missing_optional_columns_use_the_js_fallbacks():
    # imf/speed/density default to 0 and bz_norm to 0.5, as `?? 0` / `?? 0.5`.
    sparse = dict(GOOD, imf_norm=None, speed_norm=None, density_norm=None,
                  bz_norm=None, dst_omni=None, kp=None)
    s = build_frame(day({0: sparse}), 0)['scores']
    r0 = magnetopause_r0(-5.0, 5.0)
    mp = min(1.0, max(0.0, (9 - r0) / 2.4))
    assert s['GEO'] == pytest.approx(0.55 * mp + 0.30 * 0.4)
    assert s['MEO'] == pytest.approx(0.35 * 0.4)
    assert s['LEO'] == pytest.approx(0.45 * 0.4)
    assert s['Polar'] == pytest.approx(0.50 * 0.4 + 0.30 * 0.5)


def test_frame_payload_is_json_safe():
    # The payload is serialized with allow_nan=False, so a NaN leaking into
    # any field would produce invalid JSON and a blank canvas.
    import json
    for f in (build_frame(day({0: GOOD}), 0), build_frame(day(), 0)):
        json.dumps(f, allow_nan=False)
        for v in (f['row'] or {}).values():
            assert v is None or math.isfinite(v)
