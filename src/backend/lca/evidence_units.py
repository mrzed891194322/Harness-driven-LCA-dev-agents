"""Conservative checks for a unit printed immediately after a cited number.

These are literal spelling equivalences, not conversion factors. Unknown units,
compound denominators and nearby headings still require interpretation.
"""

from __future__ import annotations

import re

_FAMILIES = (
    {"mg", "g", "kg", "t", "short ton", "long ton", "ton"},
    {"mL", "L", "m³", "US gal", "imperial gal", "gal"},
    {"J", "kJ", "MJ", "GJ", "Wh", "kWh", "MWh"},
    {"W", "kW", "MW"},
    {"mm", "cm", "m", "km"},
)
_SYMBOLS = {s for family in _FAMILIES for s in family if " " not in s}
_ALIASES = {
    "千克": "kg",
    "公斤": "kg",
    "吨": "t",
    "公吨": "t",
    "tonne": "t",
    "metric ton": "t",
    "美吨": "short ton",
    "英吨": "long ton",
    "short ton": "short ton",
    "long ton": "long ton",
    "ton": "ton",
    "升": "L",
    "毫升": "mL",
    "m3": "m³",
    "加仑": "gal",
    "gallon": "gal",
    "us gallon": "US gal",
    "us gal": "US gal",
    "imperial gal": "imperial gal",
    "imperial gallon": "imperial gal",
    "美制加仑": "US gal",
    "英制加仑": "imperial gal",
    "千瓦时": "kWh",
}
_WORDS = r"(?i:(?:(?:short|long|metric) +)?tons?|tonnes?|(?:(?:US|imperial) +)?gallons?|(?:US|imperial) +gal)"
_SYMBOL = (
    r"[ \t\u00a0\u3000]*("
    + _WORDS
    + "|"
    + "|".join(
        map(re.escape, sorted(_SYMBOLS | _ALIASES.keys(), key=len, reverse=True))
    )
    + r")(?![a-zA-Z0-9²³⁻])"
)
_TOKEN = re.compile(_SYMBOL + r"(?!(?:[ \t]*[/·⋅*×^]))")
_RATE = re.compile(
    _SYMBOL
    + r"[ \t]*[/／][ \t]*(s|min|h|hr|d|a|yr|sec|hour|day|month|year|秒|分钟|分|时|小时|日|天|月|年)(?![a-zA-Z])"
)
_QUALIFIER = re.compile(
    r"\s*[(（]\s*(?:metric|short|long|US|imperial|公吨|美吨|英吨)\s*[）)]", re.I
)
_AMBIGUOUS = {"ton", "gal"}


def _label(token: str) -> str:
    if token in _SYMBOLS:
        return token
    word = " ".join(token.casefold().split()).removesuffix("s")
    return _ALIASES.get(word, word)


def conflict(
    block: str,
    offset: int,
    unit: str | None,
    result_unit: str | None,
    *,
    direct_model: bool = False,
    same_basis: bool = False,
) -> str | None:
    """Check literal units. A derived result may intentionally change dimensions."""
    if same_basis and unit:
        rate = _RATE.match(block, offset)
        declared_rate = _RATE.fullmatch(unit.strip())
        if rate and declared_rate and (
            _label(rate[1]), rate[2]
        ) == (_label(declared_rate[1]), declared_rate[2]):
            return None
        if rate or (declared_rate and _TOKEN.match(block, offset)):
            return "候选读数的原单位或时间基准不同，请另记观测后换算。"
    if not unit or not (match := _TOKEN.match(block, offset)):
        return None
    raw = _label(match[1])
    declared = _label(unit.strip())
    if raw in _AMBIGUOUS and _QUALIFIER.match(block, match.end()):
        # Postpositive qualifiers need human review, not a guessed convention.
        return None
    if raw in _AMBIGUOUS and result_unit:
        # The caller supplies result_unit only for a single-operand calculation.
        # An explicit scenario can keep the original label and cite a second
        # operand giving the conversion factor, its unit and its source.
        target = _label(result_unit.strip())
        if target != raw and any({raw, target} <= group for group in _FAMILIES):
            return "所引单位未注明制式，勿直接套换算系数。请保留原写法，若有单独的试算依据，用具名输入记录系数、单位和出处。"
    if (
        (direct_model or same_basis)
        and raw not in _AMBIGUOUS
        and declared not in _AMBIGUOUS
        and any(declared in group for group in _FAMILIES)
        and not any({raw, declared} <= group for group in _FAMILIES)
    ):
        return "原件与所填读数的量纲不同。请保留原单位，推算另附计算依据。"
    if declared == raw or not any({raw, declared} <= group for group in _FAMILIES):
        return None
    if raw in _AMBIGUOUS:
        return (
            "原文单位未注明制式，请保留原单位。明确假设另记，不能将假设当成原始读数。"
        )
    return "所引读数的原单位与声明不一致，请按原单位填报，换算另附回执。"
