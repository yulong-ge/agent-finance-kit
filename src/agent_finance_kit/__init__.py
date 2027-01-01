"""Lightweight utilities and safe-sync guards for China A-share portfolio tools."""

from .errors import AuthorizationError, BackendError, FinanceKitError, GuardError, ValidationError
from .guard import (
    DEFAULT_PROTECTED_GROUPS,
    LocalFilePortfolioBackend,
    ThsCliSubprocessBackend,
    execute_ops,
    load_ops,
    preview_ops,
    validate_ops,
    write_backup,
)
from .redaction import redact_secrets
from .symbols import (
    bare_code,
    from_em_code,
    is_st_name,
    normalize_symbol,
    to_em_code,
    to_ths_symbol,
    validate_stock_code,
)

__version__ = "0.3.0"

__all__ = [
    "AuthorizationError",
    "BackendError",
    "DEFAULT_PROTECTED_GROUPS",
    "FinanceKitError",
    "GuardError",
    "LocalFilePortfolioBackend",
    "ThsCliSubprocessBackend",
    "ValidationError",
    "__version__",
    "bare_code",
    "execute_ops",
    "from_em_code",
    "is_st_name",
    "load_ops",
    "normalize_symbol",
    "preview_ops",
    "redact_secrets",
    "to_em_code",
    "to_ths_symbol",
    "validate_ops",
    "validate_stock_code",
    "write_backup",
]
