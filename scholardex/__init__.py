"""scholarDex - AI-powered research paper search and summarization.

Public surface: the ScholarDex facade and Paper model.
"""

from .app import ScholarDex
from .errors import (
    ConfigError,
    ResolutionError,
    ScholarDexError,
    StorageError,
    SummaryError,
)
from .models import Paper, PaperRef, SummaryResult
from .summarizer import Generation, GenerationBackend

__version__ = "1.3.0"
__all__ = [
    "ScholarDex",
    "Paper",
    "PaperRef",
    "SummaryResult",
    "Generation",
    "GenerationBackend",
    "ScholarDexError",
    "ConfigError",
    "ResolutionError",
    "StorageError",
    "SummaryError",
]
