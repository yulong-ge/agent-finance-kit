"""Domain exception hierarchy for agent-finance-kit."""

from __future__ import annotations


class FinanceKitError(Exception):
    """Base exception for all agent-finance-kit failures."""


class ValidationError(FinanceKitError):
    """Raised when stock symbols, operations, or configuration inputs are invalid."""


class GuardError(FinanceKitError):
    """Raised when safe-sync guard invariants or read-back checks fail."""


class AuthorizationError(FinanceKitError):
    """Raised when a mutating operation lacks explicit confirmation flags."""


class BackendError(FinanceKitError):
    """Raised when a portfolio backend command or file operation fails."""
