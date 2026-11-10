"""Stand-ins for slowapi and drain3, installed only when they are missing.

main.py imports both. They are in requirements.txt and present in the image, but
not always in a bare checkout, and the auth suite has to import the real main.py
to prove the real app object is wired - so a missing package must not turn into
a skipped auth suite.

install() is a no-op wherever the real packages exist, so CI and the container
test the real thing. It is a module rather than inline code because the startup
tests import main.py in a subprocess, which needs the same stubs.
"""

import importlib.util
import sys
import types


def _missing(name):
    try:
        return importlib.util.find_spec(name) is None
    except (ImportError, ValueError):
        return True


def install():
    if _missing("slowapi"):
        class RateLimitExceeded(Exception):
            pass

        class Limiter:
            def __init__(self, *args, **kwargs):
                pass

            def limit(self, *args, **kwargs):
                # Returns the function unchanged: FastAPI reads each handler's
                # signature to build its parameters, so a wrapper that lost it
                # would change the routes under test.
                return lambda func: func

        slowapi = types.ModuleType("slowapi")
        slowapi.Limiter = Limiter
        slowapi._rate_limit_exceeded_handler = lambda request, exc: None
        util = types.ModuleType("slowapi.util")
        util.get_remote_address = lambda request: "127.0.0.1"
        errors = types.ModuleType("slowapi.errors")
        errors.RateLimitExceeded = RateLimitExceeded
        slowapi.util = util
        slowapi.errors = errors
        sys.modules.setdefault("slowapi", slowapi)
        sys.modules.setdefault("slowapi.util", util)
        sys.modules.setdefault("slowapi.errors", errors)

    if _missing("drain3"):
        drain3 = types.ModuleType("drain3")
        drain3.TemplateMiner = object
        config = types.ModuleType("drain3.template_miner_config")
        config.TemplateMinerConfig = object
        drain3.template_miner_config = config
        sys.modules.setdefault("drain3", drain3)
        sys.modules.setdefault("drain3.template_miner_config", config)
