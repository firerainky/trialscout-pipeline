"""Adapters for external data formats."""

from .trialscout import TrialScoutPublicationCandidate, load_trialscout_live_payload

__all__ = ["TrialScoutPublicationCandidate", "load_trialscout_live_payload"]
