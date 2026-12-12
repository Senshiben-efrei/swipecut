"""Command line: init, serve, selftest, demo."""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="swipecut", description="Swipe-to-approve layer for AI video pipelines")
    p.add_argument("--env", help="path to the .env file (default: ./.env)")
    sub = p.add_subparsers(dest="cmd", required=True)

    i = sub.add_parser("init", help="create a .env file with a fresh password and API key")
    i.add_argument("--host", default="127.0.0.1")
    i.add_argument("--port", type=int, default=8770)
    i.add_argument("--force", action="store_true")

    sub.add_parser("serve", help="run the engine and web app")

    t = sub.add_parser("selftest", help="check an integration end to end against a running engine")
    t.add_argument("--url", help="engine URL (default: from .env)")
    t.add_argument("--media", help="a video file to use (default: generated with ffmpeg)")

    d = sub.add_parser("demo", help="fill the engine with dummy content and run a fake pipeline agent")
    d.add_argument("--url", help="engine URL (default: from .env)")
    d.add_argument("--seed-only", action="store_true", help="add dummy content, don't run the fake agent")

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    if args.cmd == "init":
        from .config import new_env_file
        path = Path(args.env or ".env")
        if path.exists() and not args.force:
            sys.exit(f"{path} already exists (use --force to overwrite)")
        values = new_env_file(path, args.host, args.port)
        print(f"wrote {path} (mode 600)")
        print(f"  web password: {values['SWIPECUT_PASSWORD']}")
        print(f"  API key:      {values['SWIPECUT_API_KEY']}")
        return

    from .config import load_settings
    settings = load_settings(args.env)

    if args.cmd == "serve":
        import uvicorn
        from .app import create_app
        uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="info",
                    proxy_headers=True, forwarded_allow_ips="*")
    elif args.cmd == "selftest":
        from .selftest import run
        sys.exit(run(args.url or _local_url(settings), settings.api_key, args.media))
    elif args.cmd == "demo":
        from .demo import run as demo
        demo(args.url or _local_url(settings), settings.api_key, settings.data_dir, seed_only=args.seed_only)


def _local_url(settings) -> str:
    host = "127.0.0.1" if settings.host in ("0.0.0.0", "::") else settings.host
    return f"http://{host}:{settings.port}"


if __name__ == "__main__":
    main()
