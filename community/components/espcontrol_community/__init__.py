"""Community adapter: supplies UI limits for community devices.

Upstream (>= v2.17.0) selects each device's slot count and UI limits from a
generated header that only lists upstream's own devices. This component
force-includes ``community_ui_limits.h`` into every C++ translation unit so
that ``-DESPCONTROL_UI_PROFILE_<SLUG>`` also works for community slugs. See
``community/scripts/generate_ui_limits.py``. It also force-includes
``community_firmware_policy.h`` for community-aware release comparisons.
"""

from pathlib import Path

import esphome.codegen as cg
import esphome.config_validation as cv

CODEOWNERS = []

CONFIG_SCHEMA = cv.Schema({})

HEADER = Path(__file__).resolve().parent / "community_ui_limits.h"
POLICY_HEADER = Path(__file__).resolve().parent / "community_firmware_policy.h"


async def to_code(config):
    # C++ only: the header declares C++ namespaces and would break C compiles.
    cg.add_cxx_build_flag(f"-include{HEADER.as_posix()}")
    cg.add_cxx_build_flag(f"-include{POLICY_HEADER.as_posix()}")
