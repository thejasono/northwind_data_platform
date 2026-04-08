"""Shared primitives for CI rule implementations."""

from .compose import ComposeAccessor, load_compose
from .messages import format_section, format_violation
from .results import RuleFailureBucket

__all__ = [
    "ComposeAccessor",
    "RuleFailureBucket",
    "format_section",
    "format_violation",
    "load_compose",
]
