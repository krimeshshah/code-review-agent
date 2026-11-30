from __future__ import annotations
import fnmatch
import re
from pathlib import PurePosixPath

DENIED_BASENAMES = {
    ".env", ".env.local", ".env.production", ".env.development",
    "id_rsa", "id_ed25519", "known_hosts", "kubeconfig",
    "credentials", "credentials.json", "terraform.tfstate",
    "terraform.tfstate.backup", ".netrc",
}
DENIED_DIRS = {
    ".git", ".ssh", ".aws", ".azure", ".kube", "secrets", "credentials",
    "__pycache__", ".venv", "venv", "node_modules", ".terraform",
}
DENIED_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".tfstate"}
DENIED_GLOBS = ("*.tfstate*", ".env.*", "*secret*", "*credential*")

def is_sensitive_path(path: str) -> bool:
    pure = PurePosixPath(path.replace("\\", "/"))
    if pure.is_absolute() or ".." in pure.parts:
        return True
    if any(part.lower() in DENIED_DIRS for part in pure.parts):
        return True
    name = pure.name.lower()
    if name in DENIED_BASENAMES or pure.suffix.lower() in DENIED_SUFFIXES:
        return True
    return any(fnmatch.fnmatch(name, pattern) for pattern in DENIED_GLOBS)

def safe_repo_slug(owner: str, repo: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", owner or ""):
        raise ValueError("Invalid GitHub owner.")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", repo or ""):
        raise ValueError("Invalid GitHub repository.")
    return f"{owner}/{repo}"

def redact_sensitive_text(text: str) -> str:
    text = re.sub(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
        "[REDACTED PRIVATE KEY]", text, flags=re.DOTALL
    )
    text = re.sub(r"\bAKIA[0-9A-Z]{16}\b", "[REDACTED AWS ACCESS KEY]", text)
    text = re.sub(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b", "[REDACTED GITHUB TOKEN]", text)
    text = re.sub(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b", "[REDACTED GITHUB TOKEN]", text)
    text = re.sub(
        r"(?i)(authorization\s*:\s*bearer\s+)[A-Za-z0-9._~+/-]+=*",
        r"\1[REDACTED]", text
    )
    return text
