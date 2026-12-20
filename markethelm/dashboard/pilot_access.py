"""Closed-pilot gate for hosted sign-up.

Two optional settings restrict who can create an account:

* ``MARKETHELM_PILOT_INVITE_CODE``: a shared invite code.
* ``MARKETHELM_PILOT_ALLOWLIST_EMAILS``: comma-separated emails allowed to sign up.

With neither set, sign-up is open. With one set, that check must pass. With both
set, either a matching invite code or an allowlisted email is enough, so a code
can invite ad-hoc testers while specific emails are pre-approved.
"""

from __future__ import annotations

import hmac
import os
from dataclasses import dataclass
from typing import Optional

INVITE_CODE_ENV = "MARKETHELM_PILOT_INVITE_CODE"
ALLOWLIST_ENV = "MARKETHELM_PILOT_ALLOWLIST_EMAILS"

CLOSED_PILOT_MESSAGE = (
    "MarketHelm is in a closed pilot. Sign up with an invite code or an invited email address."
)


@dataclass(frozen=True)
class PilotGate:
    invite_code: Optional[str]
    allowlist: frozenset[str]

    @property
    def invite_code_enabled(self) -> bool:
        return self.invite_code is not None

    @property
    def allowlist_enabled(self) -> bool:
        return bool(self.allowlist)

    @property
    def enabled(self) -> bool:
        return self.invite_code_enabled or self.allowlist_enabled

    def invite_code_matches(self, candidate: Optional[str]) -> bool:
        if self.invite_code is None or not candidate:
            return False
        return hmac.compare_digest(
            candidate.strip().encode("utf-8"), self.invite_code.encode("utf-8")
        )

    def email_allowlisted(self, email: str) -> bool:
        return email.strip().lower() in self.allowlist

    def allows(self, email: str, invite_code: Optional[str]) -> bool:
        if not self.enabled:
            return True
        return self.invite_code_matches(invite_code) or self.email_allowlisted(email)

    def public_status(self) -> dict:
        """What the sign-up form may know; never the code or the allowlist."""
        return {
            "closed_pilot": self.enabled,
            "invite_code_enabled": self.invite_code_enabled,
            # With an allowlist too, an invited email can sign up without a code.
            "invite_code_required": self.invite_code_enabled and not self.allowlist_enabled,
        }


def load_pilot_gate() -> PilotGate:
    invite_code = (os.environ.get(INVITE_CODE_ENV) or "").strip() or None
    allowlist = frozenset(
        entry.strip().lower()
        for entry in (os.environ.get(ALLOWLIST_ENV) or "").split(",")
        if entry.strip()
    )
    return PilotGate(invite_code=invite_code, allowlist=allowlist)
