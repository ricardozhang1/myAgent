"""服务端运行时技能的只读快照。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    content: str
