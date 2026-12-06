"""Export the files a Hugging Face Docker Space needs into a folder, ready to upload.

    uv run python scripts/export_hf_space.py ../ringfence-space

Takes the COMMITTED files (git archive HEAD), so uncommitted edits are never deployed and .env,
databases and backups can never be included. Writes the Space's README (with its settings header)
from deploy/huggingface/README.md. Then upload the folder's contents to the Space (see docs/DEPLOY.md §3).
"""

from __future__ import annotations

import io
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Exactly what the Dockerfile copies, plus the Dockerfile itself.
PATHS = ["Dockerfile", ".dockerignore", "pyproject.toml", "uv.lock", "backend/ringfence", "frontend",
         "scripts", "config", "data/cache", "data/recordings", "data/incidents"]  # fmt: skip


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 1
    dest = Path(sys.argv[1]).resolve()
    if dest == ROOT or ROOT in dest.parents:
        print("error: choose a folder outside the repository")
        return 1
    if dest.exists() and any(dest.iterdir()):
        print(f"error: {dest} is not empty")
        return 1
    cmd = [shutil.which("git") or "git", "-C", str(ROOT), "archive", "--format=tar", "HEAD", *PATHS]
    tar = subprocess.run(cmd, check=True, capture_output=True).stdout  # noqa: S603  (fixed args, no user input)
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        t.extractall(dest, filter="data")
    shutil.copyfile(ROOT / "deploy/huggingface/README.md", dest / "README.md")
    n = sum(1 for p in dest.rglob("*") if p.is_file())
    print(f"exported {n} files to {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
