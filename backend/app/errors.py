"""Errors shared across modules."""

from __future__ import annotations


class NotFoundError(LookupError):
    """The requested email or action does not exist."""
