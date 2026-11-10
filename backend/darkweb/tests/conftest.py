import os
import sys

# The service is laid out as a script, not an installed package, so tests import
# it the way main.py does. Two entries are needed:
#
#   <service root>  - for `from app.x import y`
#   <service>/app   - because app/dark_web_engine.py does a bare
#                     `from utils.file_helpers import ...`, which only resolves
#                     with app/ itself on the path. In the running service that
#                     happens as a side effect of app/darkweb_search_service.py
#                     appending its own directory at import time, so importing
#                     dark_web_engine first would fail. Doing it here makes the
#                     import order in a test file irrelevant.
_SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _path in (_SERVICE_ROOT, os.path.join(_SERVICE_ROOT, "app")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

# backend/_shared holds the canonical platform_auth.py and the auth test
# helpers. Test-only: not inside any image, but these tests run from the
# repository, where it exists.
_SHARED_ROOT = os.path.join(os.path.dirname(_SERVICE_ROOT), "_shared")
if _SHARED_ROOT not in sys.path:
    sys.path.insert(0, _SHARED_ROOT)

import auth_test_helpers  # noqa: E402

# main.py reads JWT_SECRET at import and refuses to build the app without it.
os.environ.setdefault("JWT_SECRET", auth_test_helpers.SECRET)
os.environ.setdefault("AUTH_ENFORCED", "true")
os.environ.setdefault("DASHBOARD_ORIGIN", "http://dashboard.test:3000")
