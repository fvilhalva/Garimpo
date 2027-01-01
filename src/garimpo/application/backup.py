"""Backup diário do banco com o pg_dump do próprio container."""

import subprocess
from datetime import datetime
from pathlib import Path

KEEP = 7
TIMEOUT_SECONDS = 300


def backup(directory: Path, user: str, database: str, now: datetime) -> Path:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = directory / f"garimpo-{now:%Y%m%d-%H%M%S}.dump"
    partial = target.with_suffix(".partial")
    command = ["docker", "compose", "exec", "-T", "postgres", "pg_dump", "-Fc", "-U", user]
    with partial.open("wb") as output:
        result = subprocess.run(  # noqa: S603 - argumentos fixos e da config, sem shell
            [*command, database], stdout=output, stderr=subprocess.PIPE, timeout=TIMEOUT_SECONDS
        )
    if result.returncode != 0:
        partial.unlink()
        detail = result.stderr.decode(errors="replace").strip()[:300]
        raise RuntimeError(f"pg_dump falhou: {detail}")
    partial.rename(target)
    for old in sorted(directory.glob("garimpo-*.dump"))[:-KEEP]:
        old.unlink()
    return target
