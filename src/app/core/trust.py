"""Channel trust (SE-07).

high    signed-in session in the web workspace or the platform chat
medium  chat tool with sign-in at the own identity provider
low     mail with dmarc=pass
none    everything else
"""

from __future__ import annotations

from enum import IntEnum


class Trust(IntEnum):
    NONE = 0
    LOW = 1
    MEDIUM = 2
    HIGH = 3


# Highest level a channel below an action's minimum trust may trigger: an
# instruction from such a channel never reaches beyond a proposal or a draft.
CAP_BELOW_MINIMUM = {Trust.NONE: 1, Trust.LOW: 2, Trust.MEDIUM: 2, Trust.HIGH: 2}
