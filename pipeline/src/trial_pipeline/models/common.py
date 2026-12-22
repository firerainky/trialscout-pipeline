"""Shared model utilities."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict


class FrozenModel(BaseModel):
    """Immutable model that rejects undeclared fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")


def make_storage_key(identifier: str) -> str:
    """Convert an external identifier into a filesystem-safe key."""

    key = re.sub(r"[^a-z0-9]+", "-", identifier.strip().lower()).strip("-")
    if not key:
        raise ValueError("identifier cannot produce an empty storage key")
    return key
