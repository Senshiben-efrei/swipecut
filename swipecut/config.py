"""Settings, read from environment variables (optionally loaded from a .env file)."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines, existing env vars win."""
    if not path.is_file():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key.strip(), value)


@dataclass
class Settings:
    data_dir: Path
    validated_dir: Path
    host: str
    port: int
    password: str
    api_key: str
    secret: str
    webhook_url: str | None
    webhook_secret: str
    undo_grace: float
    min_video_seconds: float
    job_stale_minutes: float
    public_url: str

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "swipecut.db"


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(f"SWIPECUT_{name}")
    return value if value not in (None, "") else default


def load_settings(env_file: str | os.PathLike | None = None) -> Settings:
    load_dotenv(Path(env_file) if env_file else Path.cwd() / ".env")
    data_dir = Path(_env("DATA_DIR", "./data")).expanduser().resolve()
    validated = Path(_env("VALIDATED_DIR", str(data_dir / "validated"))).expanduser().resolve()
    password = _env("PASSWORD")
    api_key = _env("API_KEY")
    if not password or not api_key:
        raise SystemExit(
            "SWIPECUT_PASSWORD and SWIPECUT_API_KEY must be set. Run `swipecut init` to create a .env file."
        )
    host = _env("HOST", "127.0.0.1")
    port = int(_env("PORT", "8770"))
    return Settings(
        data_dir=data_dir,
        validated_dir=validated,
        host=host,
        port=port,
        password=password,
        api_key=api_key,
        secret=_env("SECRET", api_key + "::session"),
        webhook_url=_env("WEBHOOK_URL"),
        webhook_secret=_env("WEBHOOK_SECRET", api_key),
        undo_grace=float(_env("UNDO_GRACE_SECONDS", "10")),
        min_video_seconds=float(_env("MIN_VIDEO_SECONDS", "61")),
        job_stale_minutes=float(_env("JOB_STALE_MINUTES", "30")),
        public_url=_env("PUBLIC_URL", f"http://{host}:{port}"),
    )


def new_env_file(path: Path, host: str = "127.0.0.1", port: int = 8770) -> dict[str, str]:
    values = {
        "SWIPECUT_HOST": host,
        "SWIPECUT_PORT": str(port),
        "SWIPECUT_PASSWORD": secrets.token_urlsafe(9),
        "SWIPECUT_API_KEY": "sc_" + secrets.token_urlsafe(24),
        "SWIPECUT_SECRET": secrets.token_urlsafe(32),
        "SWIPECUT_DATA_DIR": "./data",
        "SWIPECUT_UNDO_GRACE_SECONDS": "10",
        "SWIPECUT_MIN_VIDEO_SECONDS": "61",
        "SWIPECUT_JOB_STALE_MINUTES": "30",
        "SWIPECUT_WEBHOOK_URL": "",
    }
    lines = ["# swipecut settings — keep this file private (chmod 600)"]
    lines += [f"{k}={v}" for k, v in values.items()]
    path.write_text("\n".join(lines) + "\n")
    path.chmod(0o600)
    return values
