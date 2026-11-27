"""Local prototype tools. Commands execute with the runner's OS permissions."""

from hashlib import file_digest, sha256
import json
from pathlib import Path
import stat
import subprocess

from infrastructure.shared.project.initialize import DEFAULT_STACK, STACKS
from infrastructure.utils.processes import capture_process, npm_command
from infrastructure.utils.files import normalize_newlines, read_source, save_text


EXCLUDED = {"node_modules", ".git", ".arc", "dist", "__pycache__", ".venv"}
BUILD_SNAPSHOT_EXCLUDED = EXCLUDED - {"dist"}
BUILD_ARTIFACT_DIRS = {Path("frontend/dist"), Path("backend/dist")}
BUILD_ENTRYPOINTS = {Path("frontend/dist/index.html"), Path("backend/dist/server.js")}
IMPLEMENTATION_PATHS = ("frontend/src", "frontend/public", "frontend/index.html", "frontend/package.json",
                        "frontend/vite.config.ts", "backend/src", "backend/package.json", "package.json")


class Workspace:
    def __init__(self, output: Path, requirements: Path):
        self.output = output.resolve()
        self.requirements = requirements.resolve()
        self.revision = 0

    def build_snapshot(self) -> tuple[str, str | None] | None:
        """Identify ordinary build inputs and both output trees without following links."""
        inputs, outputs = sha256(), sha256()
        entrypoints = set()
        pending = [self.output]
        try:
            templates = STACKS[DEFAULT_STACK]["templates"]
            for relative in ("package.json", "frontend/package.json", "backend/package.json"):
                baseline = json.loads((templates / relative).read_text(encoding="utf-8"))["scripts"]
                scripts = json.loads((self.output / relative).read_text(encoding="utf-8-sig"))["scripts"]
                if (not isinstance(scripts, dict) or scripts.get("build") != baseline["build"]
                        or {"prebuild", "postbuild"} & scripts.keys()):
                    return None
            while pending:
                directory = pending.pop()
                for path in sorted(directory.iterdir()):
                    if path.name in BUILD_SNAPSHOT_EXCLUDED:
                        continue
                    info = path.lstat()
                    if stat.S_ISLNK(info.st_mode) or (
                            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                        return None
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(path)
                        continue
                    if not stat.S_ISREG(info.st_mode):
                        return None
                    relative = path.relative_to(self.output)
                    target = outputs if any(relative.is_relative_to(d) for d in BUILD_ARTIFACT_DIRS) else inputs
                    with path.open("rb") as stream:
                        digest = file_digest(stream, "sha256").digest()
                    target.update(relative.as_posix().encode() + b"\0" + digest)
                    if info.st_size > 0 and relative in BUILD_ENTRYPOINTS:
                        entrypoints.add(relative)
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return inputs.hexdigest(), outputs.hexdigest() if entrypoints == BUILD_ENTRYPOINTS else None

    def implementation_fingerprint(self) -> str | None:
        """Track shipping sources and entry files without counting scratch probes as repairs."""
        digest = sha256()
        try:
            for name in IMPLEMENTATION_PATHS:
                root = self.path(name)
                paths = sorted(root.rglob("*")) if root.is_dir() else [root]
                for path in paths:
                    if path.is_file() and not path.is_symlink():
                        with path.open("rb") as stream:
                            content = file_digest(stream, "sha256").digest()
                        digest.update(path.relative_to(self.output).as_posix().encode() + b"\0" + content)
        except (OSError, ValueError):
            return None
        return digest.hexdigest()

    def path(self, name: str, *, write=False) -> Path:
        relative = Path(name)
        is_input = relative.parts and relative.parts[0] == "input"
        root = self.requirements if is_input else self.output
        target = (root / Path(*relative.parts[1:]) if is_input else root / relative).resolve()
        if not target.is_relative_to(root):
            raise ValueError("Path escapes its workspace")
        parts = target.relative_to(root).parts
        if any(part in EXCLUDED or part.startswith(".env") for part in parts):
            raise ValueError("Use application sources and requirement materials")
        if is_input and any(part.lower() in {"tests", "test", "evaluator"} for part in parts):
            raise ValueError("Read original requirements and reference assets")
        if write and is_input:
            raise ValueError("Requirement materials are read-only")
        return target

    def execute(self, action: dict, *, timeout: float) -> dict:
        tool = action.get("tool")
        if tool == "list":
            directory = self.path(action.get("path", "."))
            entries = sorted(p.name + ("/" if p.is_dir() else "") for p in directory.iterdir()
                             if p.name not in EXCLUDED and not p.name.startswith(".env"))
            return {"entries": entries[:200], "truncated": len(entries) > 200}
        if tool == "read":
            path = self.path(action["path"])
            lines = read_source(path).splitlines()
            start = int(action.get("start", 1))
            count = min(int(action.get("lines", 200)), 400)
            if start < 1 or count < 1:
                raise ValueError("start and lines must be positive")
            text = "\n".join(f"{i+1}: {line}" for i, line in
                             enumerate(lines[start-1:start-1+count], start-1))
            return {"text": text[:24000], "total_lines": len(lines),
                    "truncated": len(text) > 24000 or start - 1 + count < len(lines)}
        if tool in {"write", "replace"}:
            path = self.path(action["path"], write=True)
            content = action.get("content")
            if tool == "replace":
                content = read_source(path)
                old = normalize_newlines(action["old"])
                if not old or content.count(old) != 1:
                    raise ValueError("Replacement must match exactly once")
                content = content.replace(old, action["new"], 1)
            if not isinstance(content, str):
                raise ValueError("content must be a string")
            changed = not path.is_file() or read_source(path) != normalize_newlines(content)
            if changed:
                save_text(path, content)
                self.revision += 1
            return {"written": action["path"], "revision": self.revision}
        if tool == "run":
            argv = action.get("argv")
            if not isinstance(argv, list) or not argv or not all(isinstance(x, str) for x in argv):
                raise ValueError("argv must be a nonempty list of strings")
            if argv[0] in {"npm", "npx"}:
                command = npm_command()
                if argv[0] == "npx":
                    command = [*command[:-1], str(Path(command[-1]).with_name("npx-cli.js"))]
                argv = [*command, *argv[1:]]
            limit = 600 if action["argv"][:2] == ["npm", "install"] else 300
            seconds = min(max(float(action.get("timeout", 90)), 1), limit, timeout)
            try:
                result = capture_process(argv, cwd=self.output, timeout=seconds,
                                         env={"OPENAI_API_KEY": "", "VISUAL_API_KEY": "", "DEEPSEEK_API_KEY": ""})
            except subprocess.TimeoutExpired:
                return {"returncode": 124, "error": f"Command timed out after {seconds:.1f}s"}
            return {key: result[key] for key in ("returncode", "output", "elapsed_seconds")}
        raise ValueError(f"Unknown tool: {tool}")
