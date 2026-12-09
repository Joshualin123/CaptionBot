"""Run the backend: ``python -m captionbot --port 8765``."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import warnings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="captionbot", description="CaptionBot local backend")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("CAPTIONBOT_PORT", "8765")),
        help="Port (default: 8765, or CAPTIONBOT_PORT)",
    )
    parser.add_argument("--settings", default=None, help="Path to settings.json")
    parser.add_argument("--log-level", default="info", choices=["debug", "info", "warning", "error"])
    parser.add_argument("--auto-start", action="store_true", help="Start audio capture immediately")
    return parser


# Libraries that log one INFO line per HTTP request or model file.
_NOISY_LOGGERS = (
    "httpx",
    "httpx2",
    "httpcore",
    "httpcore2",
    "huggingface_hub",
    "urllib3",
    "filelock",
    "faster_whisper",
    "transformers",
)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # Windows without Developer Mode cannot make symlinks; the cache works
    # without them, and the warning only confuses the app log.
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    # SoundCard reports a dropped capture buffer during model loading. It is
    # harmless and repeats per load, so show it once per session.
    warnings.filterwarnings("once", message="data discontinuity in recording")
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper()),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stdout,
    )
    if args.log_level != "debug":
        for name in _NOISY_LOGGERS:
            logging.getLogger(name).setLevel(logging.ERROR)

    try:
        import uvicorn
    except ImportError:
        print("uvicorn is not installed. Run: pip install -r backend/requirements.txt", file=sys.stderr)
        return 1

    from .server import create_app

    app = create_app(settings_path=args.settings, auto_start=args.auto_start)
    logging.getLogger("captionbot").info("CaptionBot backend %s at http://%s:%s", __import__("captionbot").__version__, args.host, args.port)
    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
