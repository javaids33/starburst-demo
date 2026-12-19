"""Pure decide() table tests."""

import pytest

from console_api.features.catalog_rollout.service import DEFAULT_POLICY, decide

POL = {**DEFAULT_POLICY}


def s(queries, rate, p95=None):
    return {"queries": queries, "rate": rate, "p95_wall_s": p95}


@pytest.mark.parametrize(
    "sample, baseline, probes_ok, breach, needle",
    [
        (s(100, 0.0, 1.0), s(100, 0.0, 1.0), True, False, None),
        (s(100, 0.2, 1.0), s(100, 0.0, 1.0), True, True, "error rate"),
        (s(100, 0.05, 1.0), s(100, 0.0, 1.0), True, False, None),  # exactly at the limit is fine
        (s(4, 1.0, 9.0), s(100, 0.0, 1.0), True, False, None),  # below min_samples: not judged
        (s(100, 0.2, 1.0), s(100, 0.3, 1.0), True, False, None),  # pre-existing, not worse than baseline
        (s(100, 0.0, 2.5), s(100, 0.0, 1.0), True, True, "p95"),
        (s(100, 0.0, 2.0), s(100, 0.0, 1.0), True, False, None),
        (s(100, 0.0, 9.0), s(100, 0.0, None), True, False, None),  # no baseline p95
        (s(0, 0.0, None), s(0, 0.0, None), False, True, "probe"),  # probe failure always breaches
        ({}, {}, True, False, None),
    ],
)
def test_decide(sample, baseline, probes_ok, breach, needle):
    d = decide(sample, baseline, POL, probes_ok)
    assert d.breach is breach
    if needle:
        assert needle in d.reason


def test_decide_respects_policy():
    pol = {**POL, "max_error_rate": 0.5, "min_samples": 1}
    assert not decide(s(2, 0.4), s(0, 0.0), pol).breach
    assert decide(s(2, 0.6), s(0, 0.0), pol).breach
