import numpy as np
import pytest
from reanchor.precontact import rank_precontact


def history():
    scores = np.zeros(28)
    scores[20:23] = .9
    return scores, np.full(28, .08), np.arange(28)[:, None].astype(float)


def test_short_contact():
    scores, opening, joints = history()
    scores[21] = np.nan
    assert rank_precontact(scores, opening, joints, 0) == (None, [])


@pytest.mark.parametrize("margin", [0, 3, 7])
def test_full_window_and_margin(margin):
    scores, opening, joints = history()
    last = 20 - margin - 3
    assert rank_precontact(scores, opening, joints, margin) == (20, list(range(last, last-4, -1)))


@pytest.mark.parametrize("field", [0, 1, 2])
def test_missing_evidence(field):
    data = history()
    data[field][16] = np.nan
    _, points = rank_precontact(*data, 0)
    assert all(abs(i-16) > 2 for i in points)


def test_stable_opening_and_tie_order():
    scores, opening, joints = history()
    joints[:] = 0
    opening[:5] = np.arange(5)*.01
    assert rank_precontact(scores, opening, joints, 0) == (20, [7, 8, 9, 10])
