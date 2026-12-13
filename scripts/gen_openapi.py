"""Export OpenAPI JSON from FastAPI and regenerate TypeScript types in apps/web."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
WEB_DIR = ROOT / "apps" / "web"


def main() -> int:
    os.environ.setdefault("ENV", "test")
    os.environ.setdefault("FAKE_PROVIDERS", "1")
    sys.path.insert(0, str(API_DIR))

    from app.main import app

    tmp_schema = WEB_DIR / ".openapi.tmp.json"
    out_dts = WEB_DIR / "src" / "lib" / "api" / "schema.d.ts"
    tmp_schema.write_text(json.dumps(app.openapi(), indent=2), encoding="utf-8")
    try:
        bin_name = "openapi-typescript.cmd" if os.name == "nt" else "openapi-typescript"
        cmd = [
            str(WEB_DIR / "node_modules" / ".bin" / bin_name),
            str(tmp_schema),
            "-o",
            str(out_dts),
        ]
        subprocess.run(cmd, check=True, cwd=str(WEB_DIR))  # noqa: S603
    finally:
        if tmp_schema.exists():
            tmp_schema.unlink()
    print(f"Generated {out_dts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
