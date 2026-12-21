"""Guards for the rework model's inputs: no leakage, no member identity, stable columns."""
import pandas as pd
import pytest

from ml.features import FORBIDDEN, NOT_FEATURES, build_matrix, feature_names
from ml.generate_history import generate


@pytest.fixture(scope="module")
def history():
    return generate(300, seed=1)


def test_no_forbidden_or_identity_columns_in_features():
    names = set(feature_names())
    assert not names & FORBIDDEN
    assert not names & NOT_FEATURES


def test_matrix_has_fixed_columns_even_if_a_category_is_absent(history):
    portal_only = history[history.channel == "portal"]
    assert list(build_matrix(portal_only).columns) == feature_names()


def test_after_review_columns_are_ignored(history):
    tampered = history.copy()
    tampered["reviewer_minutes"] = 999.0
    tampered["final_outcome"] = "reopened"
    pd.testing.assert_frame_equal(build_matrix(history), build_matrix(tampered))


def test_unknown_category_fails_loudly(history):
    bad = history.head(5).copy()
    bad.loc[bad.index[0], "claim_type"] = "carrier_pigeon"
    with pytest.raises(ValueError, match="unexpected claim_type"):
        build_matrix(bad)


def test_history_has_no_member_demographics(history):
    assert not {"age", "sex", "gender", "postal_code", "member_id"} & set(history.columns)
