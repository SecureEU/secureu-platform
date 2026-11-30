"""Shared setup for the VSP tests.

Run from backend/vsp:

    cd backend/vsp && python3 -m pytest

Vulnerability_Score_Prediction is imported at collection time by more than one
test module, and that import now reads JWT_SECRET and refuses to proceed
without it, so the variable has to be set here: conftest.py is loaded before any
test module, whichever one pytest collects first.

The chdir is the same one test_severity_reconciliation.py does. It belongs here
too: MODEL_DIR is the relative path "static", so the module only imports from
this directory, and whether that chdir has happened must not depend on which
test file pytest happens to collect first.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

# backend/_shared holds the canonical platform_auth.py and the auth test
# helpers. Test-only: not inside any image, but these tests run from the
# repository, where it exists.
SHARED_ROOT = os.path.join(os.path.dirname(HERE), "_shared")
if SHARED_ROOT not in sys.path:
    sys.path.insert(0, SHARED_ROOT)

import auth_test_helpers  # noqa: E402

os.environ.setdefault("JWT_SECRET", auth_test_helpers.SECRET)
os.environ.setdefault("AUTH_ENFORCED", "true")
os.environ.setdefault("DASHBOARD_ORIGIN", "http://dashboard.test:3000")
