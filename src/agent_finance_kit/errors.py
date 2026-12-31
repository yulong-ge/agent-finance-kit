"""Domain exception hierarchy for fail-fast finance workflows."""

from __future__ import annotations


class FinanceKitError(Exception):
    """Base exception for all agent-finance-kit failures."""


class ValidationError(FinanceKitError):
    """Raised when structured input fails schema or invariant validation."""


class CalendarError(FinanceKitError):
    """Raised when trading-calendar data is missing, invalid, or mismatched."""


class EvidenceError(FinanceKitError):
    """Raised when market evidence violates traceability or freshness rules."""


class GovernanceError(FinanceKitError):
    """Raised when portfolio governance invariants fail."""


class AuthorizationError(FinanceKitError):
    """Raised when a protected or mutating operation lacks explicit authorization."""


class VideoPolicyError(FinanceKitError):
    """Raised when a video asset lacks authorization or fails completeness policy."""


class DeliveryError(FinanceKitError):
    """Raised when archiving, verification, routing, or downstream delivery fails."""
