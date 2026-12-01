"""可信技能目录发现与按需加载，不执行脚本或扩展工具权限。"""

import re
from pathlib import Path

import yaml
from langchain.tools import tool
from langchain_core.tools import BaseTool

from app.agent.runtime import AgentResultError
from app.agent.tools.files import WorkspaceFiles
from app.models.skill import Skill


def discover_skills(root: Path) -> tuple[Skill, ...]:
    """在线程中读取启动快照；配置错误使启动失败，禁止静默忽略。"""
    files = WorkspaceFiles(root, ())
    skills = []
    catalog_size = 0
    for directory in sorted(root.iterdir()):
        if directory.is_symlink():
            raise ValueError("技能目录不允许符号链接")
        if not directory.is_dir():
            continue
        name = directory.name
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name) or len(name) > 64:
            raise ValueError("技能名称须为不超过 64 字符的小写字母、数字和连字符")
        content = files.read(f"{name}/SKILL.md")
        normalized = content.replace("\r\n", "\n")
        metadata_text, separator, body = normalized[4:].partition("\n---\n")
        if not normalized.startswith("---\n") or not separator:
            raise ValueError("SKILL.md 必须有 YAML frontmatter")
        metadata = yaml.safe_load(metadata_text)
        if not isinstance(metadata, dict) or metadata.get("name") != name:
            raise ValueError("技能 name 必须与目录名一致")
        description = metadata.get("description")
        if not isinstance(description, str) or not 1 <= len(description.strip()) <= 1024:
            raise ValueError("技能 description 必须为 1–1024 字符")
        if not body.strip():
            raise ValueError("技能正文不能为空")
        catalog_size += len(name) + len(description) + 2
        if len(skills) >= 32 or catalog_size > 20000:
            raise ValueError("技能目录超过 32 项或摘要超过 20000 字符")
        skills.append(Skill(name, description.strip(), content))
    return tuple(skills)


def create_skill_tools(skills: tuple[Skill, ...]) -> list[BaseTool]:
    if not skills:
        return []
    catalog = {skill.name: skill.content for skill in skills}

    @tool
    async def load_skill(name: str) -> str:
        """按目录中公布的精确名称加载技能正文；不接收路径，不执行脚本。"""
        if name not in catalog:
            raise AgentResultError("技能未登记")
        return catalog[name]

    return [load_skill]
