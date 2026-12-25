"""Any risky action that must wait for an explicit "yes" (besides email drafts)."""
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .schemas import Result


@dataclass
class PendingConfirm:
    label: str                       # "create the daily 8:00 AM brief"
    execute: Callable[[], Result]
    cancel_message: str = "Okay, I won't."
    created: float = field(default_factory=time.time)

    def expired(self, timeout_s: float) -> bool:
        return time.time() - self.created > timeout_s
