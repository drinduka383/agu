from __future__ import annotations

import argparse
import logging
from pathlib import Path

from .config import load_config
from .logging import configure_logging
from .models import PipelineError
from .pipeline import run, with_overrides


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="agu: build a local morning edition EPUB")
    parser.add_argument("--config", type=Path, default=Path("config/example.toml"))
    parser.add_argument("--hours", type=int, help="override the configured time window")
    parser.add_argument("--output-dir", type=Path, help="override the output directory")
    parser.add_argument("--log-level", default="INFO", choices=("DEBUG", "INFO", "WARNING", "ERROR"))
    args = parser.parse_args(argv)
    configure_logging(args.log_level)
    try:
        if args.hours is not None and args.hours < 1:
            parser.error("--hours must be at least 1")
        config = with_overrides(
            load_config(args.config), hours=args.hours, output_dir=args.output_dir
        )
        result = run(config)
        logging.getLogger(__name__).info(
            "issue_ready",
            extra={"output_path": str(result.output_path), "article_count": result.selected_count},
        )
        return 0
    except (OSError, ValueError, PipelineError) as error:
        logging.getLogger(__name__).error("run_failed", extra={"error": str(error)})
        return 1
