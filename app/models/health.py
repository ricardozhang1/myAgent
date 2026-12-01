"""就绪探测的纯数据结构。"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Readiness:
    ready: bool
    checks: dict[str, Literal["ok", "not_configured", "unavailable"]]
