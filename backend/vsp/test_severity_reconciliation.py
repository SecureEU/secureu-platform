"""The CVSS score and the severity band must agree.

The score came from `cvss_score_model.pkl` and the band came, independently,
from `severity_model.pkl`, with nothing reconciling the two: "7.2 - MEDIUM" was
reachable, i.e. a score and a band that contradict each other. The band must be
derived from the score that is actually reported.

Run from this directory (the models are loaded from the relative "static" dir):

    cd backend/vsp && python3 -m pytest test_severity_reconciliation.py
"""

import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)  # MODEL_DIR is "static", relative to the working directory.
sys.path.insert(0, HERE)

import auth_test_helpers  # noqa: E402
import Vulnerability_Score_Prediction as vsp  # noqa: E402

severity_from_score = vsp.severity_from_score

VALID_METRICS = {
    "AV": "NETWORK", "AC": "LOW", "PR": "NONE", "UI": "NONE",
    "S": "UNCHANGED", "C": "HIGH", "I": "HIGH", "A": "HIGH",
}


class ConstantModel:
    """Stands in for a loaded model and always predicts the same value."""

    def __init__(self, value):
        self.value = value

    def predict(self, X):
        return [self.value]


@pytest.fixture
def client():
    """Authenticated as a normal user.

    /predict and /recalculate need a valid token but not an admin one, so the
    default client here carries a normal-user token: that is the role these
    tests are about, and it also keeps them honest about which routes are
    admin-gated. test_auth.py covers the refusals and the admin routes.
    """
    vsp.app.config["TESTING"] = True
    with vsp.app.test_client() as c:
        c.environ_base["HTTP_AUTHORIZATION"] = f"Bearer {auth_test_helpers.token()}"
        yield c


# --- the band itself -------------------------------------------------------

@pytest.mark.parametrize("score,band", [
    (0.0, "NONE"),
    (0.1, "LOW"),
    (3.9, "LOW"),
    (4.0, "MEDIUM"),
    (6.9, "MEDIUM"),
    (7.0, "HIGH"),
    (8.9, "HIGH"),
    (9.0, "CRITICAL"),
    (10.0, "CRITICAL"),
])
def test_bands_follow_cvss_31(score, band):
    assert severity_from_score(score) == band


@pytest.mark.parametrize("score", [-1.0, -0.04])
def test_scores_below_zero_clamp_to_none(score):
    assert severity_from_score(score) == "NONE"


@pytest.mark.parametrize("score", [10.4, 11.0, 99.0])
def test_scores_above_ten_clamp_to_critical(score):
    assert severity_from_score(score) == "CRITICAL"


@pytest.mark.parametrize("bad", [None, "7.2", float("nan"), float("inf"), [7.2], {}])
def test_non_numeric_is_refused_loudly(bad):
    """NaN silently becoming CRITICAL is itself a bug."""
    with pytest.raises((TypeError, ValueError)):
        severity_from_score(bad)


def test_band_matches_the_reported_score_not_the_raw_one():
    """6.96 reports as 7.0, so its band must be HIGH, not MEDIUM."""
    assert vsp.round_score(6.96) == 7.0
    assert severity_from_score(6.96) == "HIGH"
    assert vsp.round_score(3.96) == 4.0
    assert severity_from_score(3.96) == "MEDIUM"


@pytest.mark.parametrize("raw", [x / 20 for x in range(0, 201)])
def test_reported_score_and_band_never_contradict(raw):
    assert severity_from_score(raw) == severity_from_score(vsp.round_score(raw))


# --- the endpoints ---------------------------------------------------------

def _force_contradiction(monkeypatch):
    """Score model says 7.2, severity model says MEDIUM. HIGH must win."""
    classes = list(vsp.label_encoders["BASE_SEVERITY"].classes_)
    monkeypatch.setattr(vsp, "cvss_model", ConstantModel(7.2))
    monkeypatch.setattr(vsp, "severity_model", ConstantModel(classes.index("MEDIUM")))


def test_predict_derives_the_band_from_the_score(client, monkeypatch):
    _force_contradiction(monkeypatch)
    res = client.post("/predict", json={"description": "Remote code execution in the parser."})
    assert res.status_code == 200
    body = res.get_json()
    assert body["cvss_score"] == 7.2
    assert body["base_severity"] == "HIGH"


def test_recalculate_derives_the_band_from_the_score(client, monkeypatch):
    _force_contradiction(monkeypatch)
    res = client.post("/recalculate", json=VALID_METRICS)
    assert res.status_code == 200
    body = res.get_json()
    assert body["CVSS Score"] == 7.2
    assert body["Severity"] == "HIGH"


@pytest.mark.parametrize("av", ["NETWORK", "ADJACENT_NETWORK", "LOCAL", "PHYSICAL"])
def test_recalculate_accepts_every_canonical_attack_vector(client, av):
    """ADJACENT_NETWORK is the canonical token: it is what AV_encoder.pkl holds."""
    res = client.post("/recalculate", json={**VALID_METRICS, "AV": av})
    assert res.status_code == 200, res.get_json()
    body = res.get_json()
    assert body["AV"] == av
    assert "?" not in body["CVSS Vector"]


def test_recalculate_rejects_the_old_adjacent_token(client):
    res = client.post("/recalculate", json={**VALID_METRICS, "AV": "ADJACENT"})
    assert res.status_code == 400


@pytest.mark.parametrize("metrics", [
    VALID_METRICS,
    {**VALID_METRICS, "AV": "PHYSICAL", "AC": "HIGH", "PR": "HIGH", "UI": "REQUIRED"},
    {**VALID_METRICS, "C": "NONE", "I": "NONE", "A": "NONE"},
    {**VALID_METRICS, "AV": "ADJACENT_NETWORK", "S": "CHANGED", "C": "LOW"},
])
def test_recalculate_is_self_consistent(client, metrics):
    res = client.post("/recalculate", json=metrics)
    assert res.status_code == 200, res.get_json()
    body = res.get_json()
    assert body["Severity"] == severity_from_score(body["CVSS Score"])


def test_predict_is_self_consistent(client):
    res = client.post("/predict", json={
        "description": "A buffer overflow allows an authenticated local user to crash the daemon."
    })
    assert res.status_code == 200
    body = res.get_json()
    assert body["base_severity"] == severity_from_score(body["cvss_score"])
