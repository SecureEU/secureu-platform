"""mirai_stage must agree between the seeder and the logstash pipeline.

The dashboard reads mirai_stage in four places, but only seed_data.py ever wrote
it, so on live data the Stage column was blank, the MIRAI Attack Stages panel
disappeared and ?mirai_stage=X always returned 0. The pipeline now derives it
from the signature; the seeder derives it with the same rules, so seeded data
looks like pipeline data. These tests keep the two in step - if someone edits one
regex, the vocabulary check below fails.
"""

import importlib.util
import os
import re

import pytest

SQS_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PIPELINE = os.path.join(SQS_ROOT, "logstash", "pipeline", "kafka-to-opensearch.conf")


def load_seed_rules():
    """Import seed_data's rules without running its OpenSearch client."""
    source = open(os.path.join(SQS_ROOT, "seed_data.py")).read()
    namespace = {}
    # Everything up to the client construction, plus the rules block.
    header = source.split("client = OpenSearch")[0]
    rules = source.split("NOW = datetime.now(timezone.utc)")[1].split("def rand_ts")[0]
    exec("import random, re\nfrom datetime import datetime, timedelta, timezone\n" + header + rules, namespace)
    return namespace


SEED = load_seed_rules()
mirai_stage_for = SEED["mirai_stage_for"]


@pytest.mark.parametrize("signature, expected", [
    ("ET MALWARE Mirai Variant CnC Beacon", "c2_beacon"),
    ("ET TROJAN Known Bot CnC Traffic", "c2_beacon"),
    ("ET EXPLOIT Telnet Brute Force Attempt", "credential_stuffing"),
    ("ET SCAN SSH Brute Force Attempt", "credential_stuffing"),
    ("ET MALWARE Mirai Bot Credential Stuffing", "credential_stuffing"),
    ("ET EXPLOIT Default IoT Credential Login", "credential_stuffing"),
    ("ET TROJAN Mirai Variant Download Request", "propagation"),
    ("ET MALWARE IoT Bot Propagation", "propagation"),
    ("ET DOS SYN Flood Detected", "ddos_attack"),
    ("ET DOS Amplification Attack Detected", "ddos_attack"),
    ("ET TROJAN Mirai Bot Scan", "scan"),
    ("ET SCAN Nmap SYN Scan", "scan"),
    ("ET EXPLOIT CVE-2023-1234 Attempt", "exploit"),
    ("ET POLICY Outbound SSH Traffic", "unclassified"),
    ("", "unclassified"),
])
def test_stage_derivation(signature, expected):
    assert mirai_stage_for(signature) == expected


def test_credential_rules_win_over_exploit_and_scan():
    """Precedence is load-bearing: these signatures say EXPLOIT and SCAN but
    describe credential attacks, and the first matching rule wins."""
    assert mirai_stage_for("ET EXPLOIT Telnet Brute Force Attempt") != "exploit"
    assert mirai_stage_for("ET SCAN SSH Brute Force Attempt") != "scan"


def test_every_signature_gets_a_stage():
    """No alert may be left without the field, or the stage buckets would not
    sum to the alert total."""
    for signature in SEED["MIRAI_SIGNATURES"] + SEED["DDOS_SIGNATURES"] + SEED["ET_SIGNATURES"]:
        assert mirai_stage_for(signature)


def test_seeder_and_pipeline_share_one_vocabulary():
    pipeline = open(PIPELINE).read()
    emitted = set(re.findall(r'"mirai_stage"\s*=>\s*"([a-z0-9_]+)"', pipeline))

    assert emitted, "the pipeline no longer sets mirai_stage"

    seeded = {stage for stage, _ in SEED["MIRAI_STAGE_RULES"]} | {"unclassified"}
    assert emitted == seeded, (
        f"pipeline emits {sorted(emitted)} but the seeder produces {sorted(seeded)}"
    )


def test_pipeline_rules_match_the_seeder_rules():
    """Same patterns, same order."""
    pipeline = open(PIPELINE).read()
    stage_section = pipeline.split("Mirai lifecycle stage")[1].split("DDoS-specific")[0]

    pipeline_order = re.findall(r'"mirai_stage"\s*=>\s*"([a-z0-9_]+)"', stage_section)
    seeder_order = [stage for stage, _ in SEED["MIRAI_STAGE_RULES"]] + ["unclassified"]

    assert pipeline_order == seeder_order


def test_pipeline_has_a_reachable_low_severity():
    """severity_level "low" could never occur: there was no low branch, yet the
    dashboard offered it as a filter and SeverityChart labels 4 as "Low"."""
    pipeline = open(PIPELINE).read()
    levels = set(re.findall(r'"severity_level"\s*=>\s*"([a-z]+)"', pipeline))

    assert levels == {"critical", "high", "medium", "low"}


def test_stage_block_lives_inside_the_alert_branch():
    """The routing test at the top of the filter is owned elsewhere (it now also
    matches DTM's own alerts via event_kind), so this asserts the invariant
    rather than a line number: whatever that condition becomes, it still tests
    event_type, and the mirai_stage block is still nested inside it."""
    pipeline = open(PIPELINE).read()

    branch = next(
        line for line in pipeline.splitlines()
        if line.strip().startswith("if [event_type] ==") and line.strip().endswith("{")
    )
    assert '"alert"' in branch

    branch_start = pipeline.index(branch)
    stage_start = pipeline.index('"mirai_stage" => "c2_beacon"')
    http_branch = pipeline.index('[event_type] == "http"')

    assert branch_start < stage_start < http_branch, (
        "the mirai_stage block has escaped the alert branch"
    )
