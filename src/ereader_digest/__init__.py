"""agu: finite, personalized morning editions; legacy import name retained."""

from .config import load_config
from .pipeline import run

__all__ = ["load_config", "run"]
