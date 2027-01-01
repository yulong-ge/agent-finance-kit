"""Stock symbol normalization, THS/EM format conversion, and ST name detection."""

from __future__ import annotations

import re
import unicodedata

from .errors import ValidationError

_ST_PREFIX_RE = re.compile(r"^(?:\*?S\*?T|S\*?ST|S\*?PT|\*?PT)")
_SIX_DIGIT_RE = re.compile(r"^\d{6}$")
_FIVE_DIGIT_RE = re.compile(r"^\d{5}$")
_ASHARE_SUFFIX_RE = re.compile(r"^(\d{6})\.(SH|SZ|BJ|CYB|KC|SHETF|SZETF)$")
_HK_SUFFIX_RE = re.compile(r"^(\d{1,5})\.HK$")
_US_SUFFIX_RE = re.compile(r"^([A-Z][A-Z0-9.-]{0,9})\.US$")
_PREFIXED_ASHARE_RE = re.compile(r"^(SH|SZ|BJ)(\d{6})$")
_EM_CODE_RE = re.compile(r"^(\d+)\$([A-Z0-9.-]+)$")
_BK_CODE_RE = re.compile(r"^BK\d{3,}$")


def is_st_name(name: str) -> bool:
    """Detect ST, *ST, SST, S*ST, PT and full-width/spaced variants via NFKC."""
    if not isinstance(name, str):
        return False
    normalized = unicodedata.normalize("NFKC", name)
    compact = re.sub(r"\s+", "", normalized).upper()
    if not compact:
        return False
    return bool(_ST_PREFIX_RE.match(compact))


def _infer_ashare_market(digits: str) -> str:
    n = int(digits)
    if 600000 <= n <= 699999 or 500000 <= n <= 599999 or 900000 <= n <= 900999:
        return "SH"
    if 430000 <= n <= 439999 or 830000 <= n <= 879999 or 920000 <= n <= 929999:
        return "BJ"
    return "SZ"


def normalize_symbol(symbol: str) -> str:
    """Validate and normalize a symbol into canonical ``CODE.MARKET`` (or ``BKxxxx``)."""
    if not isinstance(symbol, str):
        raise ValidationError(f"证券代码必须为字符串，收到 {type(symbol).__name__}")
    raw = symbol.strip().upper()
    if not raw:
        raise ValidationError("证券代码不能为空")

    em_match = _EM_CODE_RE.fullmatch(raw)
    if em_match:
        return from_em_code(raw)

    a_match = _ASHARE_SUFFIX_RE.fullmatch(raw)
    if a_match:
        return f"{a_match.group(1)}.{a_match.group(2)}"

    hk_match = _HK_SUFFIX_RE.fullmatch(raw)
    if hk_match:
        return f"{hk_match.group(1).zfill(5)}.HK"

    us_match = _US_SUFFIX_RE.fullmatch(raw)
    if us_match:
        return f"{us_match.group(1)}.US"

    pref_match = _PREFIXED_ASHARE_RE.fullmatch(raw)
    if pref_match:
        return f"{pref_match.group(2)}.{pref_match.group(1)}"

    if _BK_CODE_RE.fullmatch(raw):
        return raw

    if _SIX_DIGIT_RE.fullmatch(raw):
        return f"{raw}.{_infer_ashare_market(raw)}"

    if _FIVE_DIGIT_RE.fullmatch(raw):
        return f"{raw}.HK"

    if re.fullmatch(r"[A-Z][A-Z0-9.-]{0,9}", raw):
        return f"{raw}.US"

    raise ValidationError(f"不支持或格式无效的证券代码: {symbol!r}")


def validate_stock_code(code: str) -> str:
    """Validate a strict A-share symbol (6 digits + .SH/.SZ/.BJ)."""
    if not isinstance(code, str):
        raise ValidationError(f"证券代码必须为字符串，收到 {type(code).__name__}")
    normalized = code.strip().upper()
    if not re.fullmatch(r"^\d{6}\.(SH|SZ|BJ)$", normalized):
        raise ValidationError(f"A 股代码格式无效，期望 6 位数字.(SH|SZ|BJ): {code!r}")
    return normalized


def bare_code(symbol: str) -> str:
    """Return the bare ticker code without market suffix or EM prefix."""
    normalized = normalize_symbol(symbol)
    return normalized.split(".", 1)[0]


def to_ths_symbol(symbol: str) -> str:
    """Convert any supported symbol into THS CLI ``CODE.MARKET`` notation."""
    normalized = normalize_symbol(symbol)
    if _BK_CODE_RE.fullmatch(normalized):
        raise ValidationError(f"同花顺自选接口不支持板块代码: {normalized}")
    return normalized


def to_em_code(symbol: str, entity_type: str = "stock") -> str:
    """Convert a supported symbol into EastMoney ``flag$CODE`` notation."""
    normalized = symbol.strip().upper()
    if not normalized:
        raise ValidationError("证券代码不能为空")
    if _EM_CODE_RE.fullmatch(normalized):
        return normalized
    if entity_type == "block" or _BK_CODE_RE.fullmatch(normalized):
        return f"90${normalized}"
    if entity_type == "stockus":
        code = normalized[:-3] if normalized.endswith(".US") else normalized
        return f"105${code}"
    if entity_type == "stockhk":
        code = normalized[:-3] if normalized.endswith(".HK") else normalized
        return f"116${code.zfill(5)}"

    canonical = normalize_symbol(normalized)
    if _BK_CODE_RE.fullmatch(canonical):
        return f"90${canonical}"
    code, market = canonical.split(".", 1)
    if market in {"SH", "KC", "SHETF"}:
        return f"1${code}"
    if market in {"SZ", "BJ", "CYB", "SZETF"}:
        return f"0${code}"
    if market == "HK":
        return f"116${code}"
    if market == "US":
        return f"105${code}"
    raise ValidationError(f"无法映射到东方财富代码格式: {symbol!r}")


def from_em_code(em_code: str) -> str:
    """Convert EastMoney ``flag$CODE`` notation into canonical ``CODE.MARKET``."""
    raw = em_code.strip().upper()
    match = _EM_CODE_RE.fullmatch(raw)
    if not match:
        raise ValidationError(f"东方财富代码格式无效，期望 flag$CODE: {em_code!r}")
    flag, code = match.group(1), match.group(2)
    if flag == "1":
        return f"{code}.SH"
    if flag == "0":
        market = "BJ" if _SIX_DIGIT_RE.fullmatch(code) and _infer_ashare_market(code) == "BJ" else "SZ"
        return f"{code}.{market}"
    if flag == "116":
        return f"{code.zfill(5)}.HK"
    if flag == "105":
        return f"{code}.US"
    if flag == "90":
        return code
    raise ValidationError(f"未知的东方财富市场标识 '{flag}': {em_code!r}")
