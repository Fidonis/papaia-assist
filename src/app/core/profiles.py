"""Start profiles for personal settings (FA-77, FA-78).

A profile sets every personal setting at once; afterwards each can be changed
on its own. Levels are not part of a profile: they stay at the ceilings'
defaults until the person changes them.
"""

from __future__ import annotations

from types import MappingProxyType

_BASE = {
    "tone": "neutral",
    "learning_mode": "ask",
    "proactivity": "on_request",
    "attentive_mode": False,
    "group_mode": "addressed_only",
    "approval_path": "page",
    "disclose_to_assistants": "free_busy",
}

START_PROFILES = MappingProxyType(
    {
        "reserved": MappingProxyType(dict(_BASE)),
        "balanced": MappingProxyType(
            {**_BASE, "proactivity": "daily_digest", "approval_path": "chat"}
        ),
        "proactive": MappingProxyType(
            {
                **_BASE,
                "proactivity": "notify",
                "attentive_mode": True,
                "learning_mode": "silent",
                "approval_path": "chat",
            }
        ),
    }
)


def apply_profile(name: str) -> dict[str, object]:
    return dict(START_PROFILES[name])
