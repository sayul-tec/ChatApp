"""Bridge /ai questions to the local OpenCode CLI ("scion").

Nodes never post these as chat messages: the WebSocket dispatcher runs
`opencode run <question>` in a subprocess and sends the answer back to the
asking user only (nothing is stored or broadcast).
"""
import asyncio
import os
import re
import shutil
import subprocess
from pathlib import Path

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")
HEADER_RE = re.compile(r"^>\s+\S+\s+·\s+\S+\s*$", re.MULTILINE)

DEFAULT_TIMEOUT = 300.0

# At most two OpenCode runs at once; each one is a full CLI process.
_SEM = asyncio.Semaphore(2)


def _candidates() -> list[Path]:
    cands: list[Path] = []
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        cands.append(Path(appdata) / "npm" / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe")
    cands.append(Path.home() / ".opencode" / "bin" / "opencode.exe")
    return cands


def find_opencode() -> str:
    """Absolute path of the opencode executable (or '' when not installed)."""
    override = os.environ.get("CHATAPP_OPENCODE_CMD", "").strip()
    if override:
        return override
    found = shutil.which("opencode.exe") or shutil.which("opencode")
    if found and found.lower().endswith(".exe"):
        return found
    for cand in _candidates():
        if cand.exists():
            return str(cand)
    return found or ""


def _argv(cmd: str, question: str) -> list[str]:
    if cmd.lower().endswith((".cmd", ".bat")):
        inner = subprocess.list2cmdline([cmd, "run", question])
        return [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/s", "/c", inner]
    return [cmd, "run", question]


def _clean_output(raw: bytes) -> str:
    text = (raw or b"").decode("utf-8", "replace")
    text = ANSI_RE.sub("", text).replace("\r\n", "\n")
    lines = [ln.rstrip() for ln in text.split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines and HEADER_RE.match(lines[0].strip()):
        lines.pop(0)  # drop the "> agent · model" banner line
    return "\n".join(lines).strip()


async def ask(question: str) -> str:
    """Ask OpenCode one question; raises RuntimeError on failure/timeout."""
    cmd = find_opencode()
    if not cmd:
        raise RuntimeError(
            "OpenCode isn't installed on the server (looked for opencode.exe in "
            "%APPDATA%\\npm and ~/.opencode/bin)."
        )
    timeout = float(os.environ.get("CHATAPP_AI_TIMEOUT", str(DEFAULT_TIMEOUT)))
    argv = _argv(cmd, question)
    async with _SEM:
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                cwd=str(Path.home()),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            raise RuntimeError(f"Could not start OpenCode: {exc}") from exc
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
            raise RuntimeError("OpenCode took too long to answer — try a shorter question.")
    answer = _clean_output(out)
    if not answer:
        raise RuntimeError("OpenCode returned an empty answer.")
    return answer
