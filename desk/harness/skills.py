from __future__ import annotations

from pathlib import Path
from typing import Any

SKILLS_DIR = Path("skills")

LOAD_SKILL_TOOL_SPEC: dict[str, Any] = {
    "toolSpec": {
        "name": "load_skill",
        "description": "Load the full SKILL.md instructions for an available skill folder when relevant.",
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Skill folder name (e.g. 'delay-apology')"},
                },
                "required": ["name"],
            }
        },
    }
}


class SkillRegistry:
    """Discovers skills/<name>/SKILL.md folders dynamically; deleting a folder removes the skill immediately."""

    def __init__(self, skills_dir: Path = SKILLS_DIR):
        self.skills_dir = skills_dir

    def discover(self) -> dict[str, dict[str, str]]:
        found: dict[str, dict[str, str]] = {}
        if not self.skills_dir.exists():
            return found
        for folder in sorted(self.skills_dir.iterdir()):
            skill_md = folder / "SKILL.md"
            if not folder.is_dir() or not skill_md.exists():
                continue
            raw = skill_md.read_text(encoding="utf-8")
            desc = self._extract_description(raw, folder.name)
            found[folder.name] = {"name": folder.name, "description": desc, "path": str(skill_md)}
        return found

    @staticmethod
    def _extract_description(text: str, fallback: str) -> str:
        for line in text.splitlines():
            if line.lower().startswith("description:"):
                return line.split(":", 1)[1].strip()
        return f"Workflow skill: {fallback}"

    def one_line_index(self) -> str:
        skills = self.discover()
        if not skills:
            return "Available skills: (none)"
        lines = [f"- {name}: {meta['description']}" for name, meta in skills.items()]
        return "Available skills (call `load_skill` when relevant):\n" + "\n".join(lines)

    def load(self, name: str) -> tuple[str, dict[str, Any]]:
        skills = self.discover()
        if name not in skills:
            return "error", {"error": f"Skill '{name}' not found. Available: {list(skills.keys())}"}
        body = Path(skills[name]["path"]).read_text(encoding="utf-8")
        return "success", {"skill": name, "instructions": body}
