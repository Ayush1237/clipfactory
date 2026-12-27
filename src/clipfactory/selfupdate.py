"""Update ClipFactory by sending the update zip to the Telegram bot (no agy, no laptop needed).

The zip is unpacked to <repo>/_update/<name>/ and its UPDATE.bat is started BY WINDOWS (explorer.exe), so it keeps
running when it stops this ClipFactory process. The installer backs up, installs, tests, rolls back on failure,
writes data/last_update.json and starts ClipFactory again; the bot then reports the result.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

from .config import ROOT

NAME = re.compile(r"^ClipFactory_v[\d.]+\.zip$", re.I)


def accept(name: str, size: int) -> str | None:
    """None if OK, else the reason."""
    if not NAME.match(name or ""):
        return "Send the update zip exactly as I gave it (ClipFactory_v….zip)."
    if size > 20 * 1024 * 1024:
        return "That file is too big for a Telegram bot download (20 MB)."
    return None


def unpack(zip_path: Path) -> Path:
    dest = ROOT / "_update" / zip_path.stem
    if dest.exists():
        import shutil
        shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        for m in z.namelist():  # no path tricks (../ or absolute paths) from a zip
            p = (dest / m).resolve()
            if not str(p).startswith(str(dest.resolve())):
                raise ValueError(f"unsafe path in zip: {m}")
        z.extractall(dest)
    found = list(dest.rglob("install_update.py"))
    if not found:
        raise ValueError("this zip has no installer")
    return found[0].parent


def launch(pkg: Path) -> str:
    """Start the installer outside this process tree."""
    if sys.platform == "win32":
        cmd = pkg / "RUN_FROM_TELEGRAM.cmd"
        cmd.write_text(f'@echo off\r\nset CF_UNATTENDED=1\r\ncd /d "{pkg}"\r\ncall UPDATE.bat "{ROOT}"\r\nexit\r\n', encoding="utf-8")
        subprocess.Popen(["explorer.exe", str(cmd)], cwd=str(pkg))
        return "started"
    subprocess.Popen([sys.executable, str(pkg / "install_update.py"), str(ROOT)], cwd=str(pkg),
                     start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "started"


def report_last(data: Path) -> str | None:
    """Once after an update: what happened (installer writes data/last_update.json)."""
    p = data / "last_update.json"
    if not p.exists():
        return None
    try:
        st = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return None
    if st.get("reported"):
        return None
    st["reported"] = True
    p.write_text(json.dumps(st), encoding="utf-8")
    if st.get("ok"):
        return f"✅ Update installed: v{st.get('version', '?')}. {st.get('note', '')}".strip()
    return f"⚠️ Update failed and was rolled back (you're on the previous version). {st.get('note', '')[:300]}"
