"""Rebuild the static landing proof from the checked-in, staged waitlist capture only."""

import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from takefork.media import export_bundle

HERE = Path(__file__).resolve().parent
SITE = HERE.parent / "apps" / "site" / "assets"


def picture(source, second, target):
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-ss",
            str(second),
            "-i",
            str(source),
            "-frames:v",
            "1",
            "-quality",
            "90",
            "-c:v",
            "libwebp",
            str(target),
        ],
        check=True,
    )


def main():
    manifest = json.loads((HERE / "sample/manifest.json").read_text(encoding="utf-8"))
    src = HERE / "sample/source.mp4"
    if manifest.get("source_sha256") != hashlib.sha256(src.read_bytes()).hexdigest():
        raise SystemExit("Sample digest mismatch. Do not use a private recording here.")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "proof"
        export_bundle(src, out, manifest, evidence_approved=True)
        picture(out / "demo.mp4", 10, out / "worked.webp")
        picture(out / "evidence/attempt-a.mp4", 7, out / "failed.webp")
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-i",
                str(src),
                "-vf",
                "fps=1/3,scale=176:99,tile=12x1",
                "-frames:v",
                "1",
                "-quality",
                "82",
                "-c:v",
                "libwebp",
                str(out / "strip.webp"),
            ],
            check=True,
        )
        shutil.copytree(out, SITE, dirs_exist_ok=True)


if __name__ == "__main__":
    main()
