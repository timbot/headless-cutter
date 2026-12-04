"""Entrypoint for running the cutterd HTTP daemon."""

from __future__ import annotations

import argparse
import logging
import os

import uvicorn

from .app import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the headless-cutter HTTP daemon (cutterd)")
    parser.add_argument("--host", default=os.environ.get("CUTTER_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("CUTTER_PORT", "8765")))
    parser.add_argument(
        "--backend",
        choices=("usb", "mock"),
        default=os.environ.get("CUTTER_BACKEND", "usb"),
        help="Device backend: 'usb' for live Cameo 5A, 'mock' for simulator",
    )
    parser.add_argument("--log-level", default=os.environ.get("CUTTER_LOG_LEVEL", "info"))
    args = parser.parse_args()

    os.environ["CUTTER_BACKEND"] = args.backend
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    app = create_app()
    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)


if __name__ == "__main__":
    main()
