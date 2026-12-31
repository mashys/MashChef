"""Unit normalization, recipe-measure parsing, and deterministic conversions.

All conversions use exact ``Decimal`` arithmetic:

* Mass units convert through grams.
* Volume units use US customary kitchen measures and convert through millilitres.
* Count units are recognized but never converted to mass or volume.

Cooking measures come from free text, so parsing is deliberately conservative:
anything ambiguous (ranges, negative values, zero denominators, unknown units)
is reported as unparsed/unconvertible instead of being guessed.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re
import unicodedata
from typing import Literal

UnitKind = Literal['mass', 'volume', 'count']


class UnitConversionError(ValueError):
    """Base class for unit and quantity conversion failures."""


class UnknownUnitError(UnitConversionError):
    """Raised when a unit is blank or not in the known unit tables."""


class IncompatibleUnitError(UnitConversionError):
    """Raised when units cannot be converted into the requested unit."""


MASS_GRAMS: dict[str, Decimal] = {
    'g': Decimal('1'),
    'kg': Decimal('1000'),
    'oz': Decimal('28.349523125'),
    'lb': Decimal('453.59237'),
}

VOLUME_ML: dict[str, Decimal] = {
    'ml': Decimal('1'),
    'l': Decimal('1000'),
    'tsp': Decimal('4.92892159375'),
    'tbsp': Decimal('14.78676478125'),
    'cup': Decimal('236.5882365'),
}

COUNT_UNITS = frozenset({'pcs'})

UNIT_KINDS: dict[str, UnitKind] = {
    **{unit: 'mass' for unit in MASS_GRAMS},
    **{unit: 'volume' for unit in VOLUME_ML},
    **{unit: 'count' for unit in COUNT_UNITS},
}

_UNIT_ALIAS_GROUPS: dict[str, tuple[str, ...]] = {
    'g': ('g', 'gm', 'gms', 'gram', 'grams'),
    'kg': ('kg', 'kgs', 'kilo', 'kilos', 'kilogram', 'kilograms'),
    'oz': ('oz', 'ounce', 'ounces'),
    'lb': ('lb', 'lbs', 'pound', 'pounds'),
    'ml': ('ml', 'mls', 'milliliter', 'milliliters', 'millilitre', 'millilitres'),
    'l': ('l', 'liter', 'liters', 'litre', 'litres'),
    'tsp': ('tsp', 'tsps', 'teaspoon', 'teaspoons'),
    'tbsp': ('tbsp', 'tbsps', 'tbs', 'tablespoon', 'tablespoons'),
    'cup': ('cup', 'cups'),
    'pcs': ('pc', 'pcs', 'piece', 'pieces', 'whole', 'each', 'ea', 'item', 'items'),
}

UNIT_ALIASES: dict[str, str] = {
    alias: canonical
    for canonical, aliases in _UNIT_ALIAS_GROUPS.items()
    for alias in aliases
}

_UNICODE_FRACTIONS = {
    '¼': '1/4',
    '½': '1/2',
    '¾': '3/4',
    '⅐': '1/7',
    '⅑': '1/9',
    '⅒': '1/10',
    '⅓': '1/3',
    '⅔': '2/3',
    '⅕': '1/5',
    '⅖': '2/5',
    '⅗': '3/5',
    '⅘': '4/5',
    '⅙': '1/6',
    '⅚': '5/6',
    '⅛': '1/8',
    '⅜': '3/8',
    '⅝': '5/8',
    '⅞': '7/8',
}

_MIXED_FRACTION_RE = re.compile(r'^(\d+)(?:\s*-\s*|\s+)(\d+)\s*/\s*(\d+)\s*(.*)$')
_FRACTION_RE = re.compile(r'^(\d+)\s*/\s*(\d+)\s*(.*)$')
_DECIMAL_RE = re.compile(r'^(\d+(?:\.\d+)?|\.\d+)\s*(.*)$')

# A number with an optional fraction, used only to spot ranges such as
# "2-3 cups" or "1/2 - 1 cup". Hyphenated mixed numbers ("1-1/2 cups") are
# matched by _MIXED_FRACTION_RE before this range check runs.
_NUMBER_PATTERN = r'(?:\d+\s+\d+\s*/\s*\d+|\d+\s*/\s*\d+|\d+(?:\.\d+)?)'
_RANGE_RE = re.compile(
    rf'^{_NUMBER_PATTERN}\s*(?:[-\u2013\u2014]|\bto\b)\s*{_NUMBER_PATTERN}(?!\s*/)'
)


@dataclass(frozen=True)
class ParsedMeasure:
    """Result of parsing a free-text recipe measure.

    ``quantity`` is ``None`` when no unambiguous leading number was found.
    ``unit`` is the canonical known unit, or ``None`` when the remaining text is
    blank or not a recognized unit. ``unit_text`` always preserves that
    remaining text (lowercased and whitespace-collapsed) for diagnostics.
    """

    raw: str
    quantity: Decimal | None
    unit: str | None
    unit_text: str

    @property
    def unit_kind(self) -> UnitKind | None:
        if self.unit is None:
            return None
        return UNIT_KINDS.get(self.unit)

    @property
    def is_parsed(self) -> bool:
        return self.quantity is not None and self.unit is not None


def normalize_unit(unit: str | None) -> str | None:
    """Return the canonical unit name, or ``None`` if it is blank/unknown."""

    if unit is None:
        return None
    key = unicodedata.normalize('NFKC', str(unit)).strip().lower()
    key = ' '.join(key.split())
    if not key:
        return None
    key = key.rstrip('.')
    return UNIT_ALIASES.get(key)


def unit_kind(unit: str | None) -> UnitKind | None:
    """Return ``'mass'``, ``'volume'``, ``'count'``, or ``None`` if unknown."""

    canonical = normalize_unit(unit)
    if canonical is None:
        return None
    return UNIT_KINDS.get(canonical)


def parse_measure(raw: str | int | float | Decimal | None) -> ParsedMeasure:
    """Parse a free-text measure into a quantity and optional canonical unit.

    Supported leading quantities: integers, decimals, simple fractions,
    mixed numbers (``1 1/2`` / ``1-1/2``), and unicode fractions (``½``).
    Units may be attached directly (``100g``) or separated by whitespace.
    Unparseable or ambiguous input returns ``quantity=None``; it never raises.
    """

    raw_text = '' if raw is None else str(raw)
    text = _clean_measure_text(raw_text)
    if not text:
        return ParsedMeasure(raw=raw_text, quantity=None, unit=None, unit_text='')

    match = _MIXED_FRACTION_RE.match(text)
    if match:
        whole, numerator, denominator, remainder = match.groups()
        quantity = _mixed_fraction(whole, numerator, denominator)
        if quantity is None:
            return _unparsed(raw_text, text)
        return _parsed(raw_text, quantity, remainder)

    if _RANGE_RE.match(text):
        return _unparsed(raw_text, text)

    match = _FRACTION_RE.match(text)
    if match:
        numerator, denominator, remainder = match.groups()
        quantity = _fraction(numerator, denominator)
        if quantity is None:
            return _unparsed(raw_text, text)
        return _parsed(raw_text, quantity, remainder)

    match = _DECIMAL_RE.match(text)
    if match:
        number, remainder = match.groups()
        try:
            quantity = Decimal(number)
        except InvalidOperation:
            return _unparsed(raw_text, text)
        return _parsed(raw_text, quantity, remainder)

    return _unparsed(raw_text, text)


def convert_quantity(
    quantity: Decimal | int | float | str,
    from_unit: str,
    to_unit: str,
) -> Decimal:
    """Convert ``quantity`` between two compatible known units.

    Raises ``UnknownUnitError`` for blank/unknown units,
    ``IncompatibleUnitError`` when unit kinds differ (or for count units that
    are not identical), and ``UnitConversionError`` for invalid quantities.
    """

    from_canonical = _require_unit(from_unit)
    to_canonical = _require_unit(to_unit)
    value = _validated_quantity(quantity)

    from_kind = UNIT_KINDS[from_canonical]
    to_kind = UNIT_KINDS[to_canonical]
    if from_kind != to_kind:
        raise IncompatibleUnitError(
            f'Cannot convert from {from_kind} unit {from_canonical!r} '
            f'to {to_kind} unit {to_canonical!r}'
        )
    if from_kind == 'count':
        return value
    table = MASS_GRAMS if from_kind == 'mass' else VOLUME_ML
    return value * table[from_canonical] / table[to_canonical]


def to_grams(
    quantity: Decimal | int | float | str,
    unit: str,
    *,
    density_g_per_ml: Decimal | int | float | str | None = None,
) -> Decimal:
    """Convert a quantity to grams when the conversion is justified.

    Mass units convert exactly. Volume units require an explicit density
    (``density_g_per_ml``); without one, ``IncompatibleUnitError`` is raised.
    Count units are never converted to grams.
    """

    canonical = _require_unit(unit)
    value = _validated_quantity(quantity)
    kind = UNIT_KINDS[canonical]

    if kind == 'mass':
        return value * MASS_GRAMS[canonical]
    if kind == 'volume':
        if density_g_per_ml is None:
            raise IncompatibleUnitError(
                f'Cannot convert volume unit {canonical!r} to grams without a density'
            )
        density = _to_decimal(density_g_per_ml, 'density_g_per_ml')
        if density <= 0:
            raise UnitConversionError('density_g_per_ml must be greater than zero')
        return value * VOLUME_ML[canonical] * density
    raise IncompatibleUnitError(f'Cannot convert count unit {canonical!r} to grams')


def _clean_measure_text(raw: str) -> str:
    text = raw.replace('\u00a0', ' ')
    for symbol, fraction in _UNICODE_FRACTIONS.items():
        if symbol in text:
            text = text.replace(symbol, f' {fraction} ')
    text = unicodedata.normalize('NFKC', text)
    text = text.replace('\u2044', '/')
    return ' '.join(text.split())


def _parsed(raw_text: str, quantity: Decimal, remainder: str) -> ParsedMeasure:
    unit_text = ' '.join(remainder.split()).strip().lower()
    unit = normalize_unit(unit_text) if unit_text else None
    return ParsedMeasure(
        raw=raw_text,
        quantity=quantity,
        unit=unit,
        unit_text=unit_text,
    )


def _unparsed(raw_text: str, cleaned_text: str) -> ParsedMeasure:
    return ParsedMeasure(
        raw=raw_text,
        quantity=None,
        unit=None,
        unit_text=cleaned_text.lower(),
    )


def _fraction(numerator: str, denominator: str) -> Decimal | None:
    denominator_value = int(denominator)
    if denominator_value == 0:
        return None
    return Decimal(int(numerator)) / Decimal(denominator_value)


def _mixed_fraction(whole: str, numerator: str, denominator: str) -> Decimal | None:
    fraction = _fraction(numerator, denominator)
    if fraction is None:
        return None
    return Decimal(int(whole)) + fraction


def _require_unit(unit: str | None) -> str:
    canonical = normalize_unit(unit)
    if canonical is None:
        raise UnknownUnitError(f'Unknown unit: {unit!r}')
    return canonical


def _to_decimal(value: object, name: str = 'quantity') -> Decimal:
    if isinstance(value, bool):
        raise UnitConversionError(f'{name} must be a finite number')
    try:
        if isinstance(value, Decimal):
            result = value
        elif isinstance(value, int):
            result = Decimal(value)
        elif isinstance(value, float):
            result = Decimal(str(value))
        elif isinstance(value, str):
            result = Decimal(value.strip())
        else:
            result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise UnitConversionError(f'{name} must be a finite number') from None
    if not result.is_finite():
        raise UnitConversionError(f'{name} must be a finite number')
    return result


def _validated_quantity(quantity: object) -> Decimal:
    value = _to_decimal(quantity, 'quantity')
    if value < 0:
        raise UnitConversionError('quantity must not be negative')
    return value
