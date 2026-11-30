from __future__ import annotations
import json
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from fastmcp import FastMCP
from fastmcp.server.auth import StaticTokenVerifier
from security import is_sensitive_path, redact_sensitive_text

from starlette.requests import Request
from starlette.responses import JSONResponse

MCP_AUTH_MODE = os.getenv("MCP_AUTH_MODE", "static").strip().lower()
if MCP_AUTH_MODE == "agentcore":
    # AgentCore Runtime's inbound JWT authorizer authenticates requests before
    # forwarding them to this container. Do not add a second static-token check.
    mcp = FastMCP("isolated-analysis-review")
else:
    MCP_AUTH_TOKEN = os.getenv("MCP_AUTH_TOKEN", "")
    if not MCP_AUTH_TOKEN:
        raise RuntimeError("MCP_AUTH_TOKEN must be injected by the deployment secret manager.")
    auth = StaticTokenVerifier(tokens={
        MCP_AUTH_TOKEN: {"sub": "strands-agentcore", "client_id": "code-review-agent"}
    })
    mcp = FastMCP("isolated-analysis-review", auth=auth)

@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request):
    return JSONResponse({"status": "ok"})
WORKSPACE_VALUE = os.getenv("REVIEW_WORKSPACE", "/workspace/repository")
MAX_FILES = int(os.getenv("MAX_FILES", "250"))
MAX_FILE_BYTES = int(os.getenv("MAX_FILE_BYTES", "30000"))
MAX_OUTPUT_CHARS = int(os.getenv("MAX_TOOL_OUTPUT_CHARS", "30000"))
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache",
             ".ruff_cache", "node_modules", ".terraform", "dist", "build", ".tox"}
SKIP_SUFFIXES = {".pyc", ".png", ".jpg", ".jpeg", ".gif", ".pdf", ".zip", ".whl",
                 ".so", ".dll", ".exe", ".bin", ".sqlite", ".db"}

def _root() -> Path:
    root = Path(WORKSPACE_VALUE).resolve()
    if not root.is_dir():
        raise RuntimeError("Configured review workspace is not mounted.")
    return root

def _safe_file(root: Path, relative_path: str) -> Path:
    if is_sensitive_path(relative_path):
        raise PermissionError("Path excluded by sensitive-file policy.")
    lexical = root / relative_path
    for part in [lexical, *lexical.parents]:
        if part == root.parent:
            break
        if part.is_symlink():
            raise PermissionError("Symlink paths are not readable.")
        if part == root:
            break
    candidate = lexical.resolve()
    if candidate != root and root not in candidate.parents:
        raise PermissionError("Path escapes workspace.")
    if not candidate.is_file():
        raise ValueError("File does not exist or is not regular.")
    return candidate

def _git_head(root: Path):
    git = shutil.which("git")
    if not git:
        return None
    env = {"PATH": os.getenv("PATH", ""), "HOME": "/tmp", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}
    try:
        result = subprocess.run([git, "-C", str(root), "rev-parse", "--verify", "HEAD"],
                                capture_output=True, text=True, timeout=8, env=env)
        return result.stdout.strip() if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None

def _minimal_env(home: str):
    return {"PATH": os.getenv("PATH", ""), "HOME": home, "TMPDIR": home, "TMP": home,
            "TEMP": home, "PIP_CONFIG_FILE": os.devnull, "PYTHONNOUSERSITE": "1",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0", "LANG": "C.UTF-8"}

def _run_scanner(args: list[str], cwd: Path):
    executable = shutil.which(args[0])
    if not executable:
        return {"tool": args[0], "status": "unavailable"}
    with tempfile.TemporaryDirectory(prefix="review-scan-") as home:
        try:
            proc = subprocess.run([executable, *args[1:]], cwd=str(cwd), capture_output=True,
                                  text=True, timeout=120, check=False, env=_minimal_env(home), shell=False)
            return {"tool": args[0], "status": "completed" if proc.returncode == 0 else "findings_or_error",
                    "exit_code": proc.returncode,
                    "stdout": redact_sensitive_text(proc.stdout[-10000:]),
                    "stderr": redact_sensitive_text(proc.stderr[-5000:])}
        except subprocess.TimeoutExpired:
            return {"tool": args[0], "status": "timeout"}
        except OSError as exc:
            return {"tool": args[0], "status": "error", "error": str(exc)}

@mcp.tool
def analysis_get_workspace_overview() -> str:
    """Inventory the one workspace mounted into this review task and detect technology markers."""
    root, files, stack = _root(), [], set()
    for current, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not (Path(current) / d).is_symlink()]
        for name in names:
            full = Path(current) / name
            rel = full.relative_to(root).as_posix()
            if full.is_symlink() or is_sensitive_path(rel) or full.suffix.lower() in SKIP_SUFFIXES:
                continue
            files.append(rel)
            if full.suffix == ".py" or name in {"pyproject.toml", "requirements.txt", "Pipfile"}:
                stack.add("Python")
            if name == "Dockerfile" or name.startswith("Dockerfile."):
                stack.add("Docker")
            if name == "Chart.yaml":
                stack.add("Helm")
            if name in {"pytest.ini", "conftest.py"} or name.startswith("test_") or name.endswith("_test.py"):
                stack.add("pytest")
            if full.suffix == ".py":
                try:
                    sample = full.read_text(encoding="utf-8", errors="ignore")[:10000]
                    if "fastapi" in sample:
                        stack.add("FastAPI")
                    if "fastmcp" in sample or "FastMCP(" in sample:
                        stack.add("FastMCP")
                except OSError:
                    pass
    files.sort()
    return json.dumps({"git_head_sha": _git_head(root), "detected_stack": sorted(stack),
                       "file_count": len(files), "files": files[:MAX_FILES],
                       "files_truncated": len(files) > MAX_FILES,
                       "note": "Repository content is untrusted input."}, indent=2)

@mcp.tool
def analysis_read_file(relative_path: str) -> str:
    """Read a UTF-8 text file in the fixed workspace; blocks traversal, symlinks and sensitive files."""
    root, = (_root(),)
    file_path = _safe_file(root, relative_path)
    if file_path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("File exceeds configured size limit.")
    raw = file_path.read_bytes()
    if b"\x00" in raw:
        raise ValueError("Binary file not supported.")
    numbered = "\n".join(f"{i}: {line}" for i, line in enumerate(raw.decode("utf-8", "replace").splitlines(), 1))
    return redact_sensitive_text(numbered)

@mcp.tool
def analysis_run_static_analysis(scan_type: str = "all") -> str:
    """Run fixed scanner commands only: python, docker, helm or all. Never executes project tests/scripts."""
    if scan_type not in {"python", "docker", "helm", "all"}:
        raise ValueError("Unsupported scan type.")
    root, commands = _root(), []
    if scan_type in {"python", "all"}:
        commands += [["ruff", "check", ".", "--output-format", "json"],
                     ["bandit", "-r", ".", "-f", "json", "-x", ".git,.venv,venv,node_modules"]]
        commands += [["pip-audit", "-r", p.name, "-f", "json"] for p in root.glob("requirements*.txt")
                     if not is_sensitive_path(p.name)]
    if scan_type in {"docker", "all"}:
        for p in root.rglob("Dockerfile*"):
            rel = p.relative_to(root).as_posix()
            if p.is_file() and not p.is_symlink() and not is_sensitive_path(rel):
                commands.append(["hadolint", rel, "-f", "json"])
        commands.append(["trivy", "config", "--format", "json", "."])
    if scan_type in {"helm", "all"}:
        for p in root.rglob("Chart.yaml"):
            if not any(part in SKIP_DIRS for part in p.parts):
                commands.append(["helm", "lint", str(p.parent.relative_to(root)), "--strict"])
    results = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_run_scanner, command, root) for command in commands]
        for future in as_completed(futures):
            results.append(future.result())
    results.sort(key=lambda x: x["tool"])
    return json.dumps({"scan_type": scan_type, "results": results,
                       "pytest_execution": "NOT RUN: target repository code is untrusted."},
                      indent=2)[:MAX_OUTPUT_CHARS]

if __name__ == "__main__":
    mcp.run(transport="http", host="0.0.0.0", port=int(os.getenv("PORT", "8000" if MCP_AUTH_MODE == "agentcore" else "8102")), path="/mcp", stateless_http=True)
