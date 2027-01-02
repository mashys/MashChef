"""Deterministic nutrition math, measure resolution, and cache-first lookups.

USDA FoodData Central nutrient values (and ``NutritionCache`` rows) are stored
per 100 g of food. Recipe nutrition math stays in exact ``Decimal`` arithmetic
until values are rounded for display.

Measure handling is deliberately conservative:

* Mass measures (``g``, ``kg``, ``oz``, ``lb``) convert to grams exactly.
* Volume measures use US kitchen measures. They are included in totals but are
  always marked ``estimated``. An explicit density may be supplied; otherwise a
  transparent 1 g/mL assumption is used.
* Count measures (``pcs``) require an explicit grams-per-piece value and are
  marked ``estimated`` because piece sizes vary.
* Unparseable measures, unknown units, or foods without a USDA match are
  excluded and reported as ``unmapped`` instead of being guessed.

``lookup_nutrition`` checks ``NutritionCache`` first, searches FoodData Central
for misses, batch-fetches the chosen FDC IDs, saves new cache rows, and returns
macros per 100 g.

Because ``NutritionCache`` is imported from ``pantry.models``, this module must
be imported after Django is configured (for example through ``manage.py`` or
``django.setup()`` in a standalone script). USDA errors such as
``USDARateLimitError`` (HTTP 429) and ``USDAConfigError`` are never swallowed
here; ``lookup_nutrition`` and ``calculate_recipe_nutrition`` let them propagate
so callers can decide how to back off or report them.

Returned totals are ``Decimal`` values for exact math; convert or round them
before JSON serialization.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import math
from typing import Any

from pantry.models import NutritionCache
from services.diff import normalize_name
from services.units import (
    UnitConversionError,
    parse_measure,
    to_grams,
    unit_kind,
)
from services.usda import USDAClient

NUTRIENT_KEYS = ('kcal', 'protein', 'carbs', 'fat')
PER_100_G = Decimal('100')
DEFAULT_VOLUME_DENSITY_G_PER_ML = Decimal('1')
USDA_SEARCH_PAGE_SIZE = 5


@dataclass(frozen=True)
class ResolvedMeasure:
    """Result of resolving a free-text recipe measure to grams."""

    raw: str
    quantity: Decimal | None
    unit: str | None
    unit_text: str
    grams: Decimal | None
    estimated: bool
    reason: str

    @property
    def mapped(self) -> bool:
        return self.grams is not None

    @property
    def status(self) -> str:
        if self.grams is None:
            return 'unmapped'
        return 'estimated' if self.estimated else 'exact'


def resolve_measure(
    measure: Any,
    *,
    density_g_per_ml: Any = None,
    grams_per_piece: Any = None,
) -> ResolvedMeasure:
    """Resolve a recipe measure into grams using conservative assumptions.

    ``reason`` explains the result: ``mass``, ``volume_default_density``,
    ``volume_density``, ``count_piece_weight``, ``unparsed``, ``unknown_unit``,
    or ``count_without_piece_weight``. Invalid density or piece-weight values
    raise ``UnitConversionError`` when used for a volume or count measure;
    values supplied for other measure kinds are ignored.
    """

    parsed = parse_measure(measure)
    if parsed.quantity is None or parsed.unit is None:
        reason = 'unparsed' if parsed.quantity is None else 'unknown_unit'
        return ResolvedMeasure(
            raw=parsed.raw,
            quantity=parsed.quantity,
            unit=parsed.unit,
            unit_text=parsed.unit_text,
            grams=None,
            estimated=False,
            reason=reason,
        )

    kind = unit_kind(parsed.unit)
    if kind == 'mass':
        grams = to_grams(parsed.quantity, parsed.unit)
        return ResolvedMeasure(
            raw=parsed.raw,
            quantity=parsed.quantity,
            unit=parsed.unit,
            unit_text=parsed.unit_text,
            grams=grams,
            estimated=False,
            reason='mass',
        )

    if kind == 'volume':
        if density_g_per_ml is None:
            density = DEFAULT_VOLUME_DENSITY_G_PER_ML
            reason = 'volume_default_density'
        else:
            density = density_g_per_ml
            reason = 'volume_density'
        grams = to_grams(
            parsed.quantity,
            parsed.unit,
            density_g_per_ml=density,
        )
        return ResolvedMeasure(
            raw=parsed.raw,
            quantity=parsed.quantity,
            unit=parsed.unit,
            unit_text=parsed.unit_text,
            grams=grams,
            estimated=True,
            reason=reason,
        )

    if kind == 'count':
        if grams_per_piece is None:
            return ResolvedMeasure(
                raw=parsed.raw,
                quantity=parsed.quantity,
                unit=parsed.unit,
                unit_text=parsed.unit_text,
                grams=None,
                estimated=False,
                reason='count_without_piece_weight',
            )
        try:
            piece_grams = _to_decimal(grams_per_piece, 'grams_per_piece')
        except ValueError:
            raise UnitConversionError(
                'grams_per_piece must be a finite positive number'
            ) from None
        if piece_grams <= 0:
            raise UnitConversionError(
                'grams_per_piece must be greater than zero'
            )
        grams = parsed.quantity * piece_grams
        return ResolvedMeasure(
            raw=parsed.raw,
            quantity=parsed.quantity,
            unit=parsed.unit,
            unit_text=parsed.unit_text,
            grams=grams,
            estimated=True,
            reason='count_piece_weight',
        )

    return ResolvedMeasure(
        raw=parsed.raw,
        quantity=parsed.quantity,
        unit=parsed.unit,
        unit_text=parsed.unit_text,
        grams=None,
        estimated=False,
        reason='unknown_unit',
    )


def scale_nutrients(
    nutrients_per_100g: Mapping[str, Any],
    grams: Any,
) -> dict[str, Decimal]:
    """Scale per-100 g nutrients to ``grams`` using exact Decimal math."""

    if not isinstance(nutrients_per_100g, Mapping):
        raise TypeError('nutrients_per_100g must be a mapping')
    amount = _to_decimal(grams, 'grams')
    if amount < 0:
        raise ValueError('grams must not be negative')
    factor = amount / PER_100_G
    return {
        key: _nutrient_decimal(nutrients_per_100g, key) * factor
        for key in NUTRIENT_KEYS
    }


def sum_nutrition(
    items: Iterable[Mapping[str, Any]],
) -> dict[str, Decimal]:
    """Sum nutrient mappings into exact Decimal totals."""

    if items is None or isinstance(items, (str, bytes, Mapping)):
        raise TypeError('items must be an iterable of nutrient mappings')
    totals = {key: Decimal('0') for key in NUTRIENT_KEYS}
    for index, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise TypeError(f'Nutrient entry at index {index} must be a mapping')
        for key in NUTRIENT_KEYS:
            totals[key] += _nutrient_decimal(item, key)
    return totals


def per_serving(
    total_nutrition: Mapping[str, Any],
    servings: int,
) -> dict[str, Decimal]:
    """Divide exact nutrient totals evenly across a positive serving count."""

    if (
        isinstance(servings, bool)
        or not isinstance(servings, int)
        or servings < 1
    ):
        raise ValueError('servings must be a positive integer')
    if not isinstance(total_nutrition, Mapping):
        raise TypeError('total_nutrition must be a mapping')
    divisor = Decimal(servings)
    return {
        key: _nutrient_decimal(total_nutrition, key) / divisor
        for key in NUTRIENT_KEYS
    }


def lookup_nutrition(
    names: Iterable[str],
    *,
    client: Any = None,
) -> dict[str, dict[str, Any]]:
    """Return per-100 g nutrition for ingredient names, cache-first.

    Results are a mapping keyed by ``normalize_name(name)``. Each value has
    ``name``, ``normalized_name``, ``matched``, ``source`` (``cache``,
    ``usda``, or ``None``), ``fdc_id``, ``nutrients``, and ``reason``.

    Cache rows are read in one query. Misses are searched one by one, the
    first result with a usable kcal value is selected, and all selected FDC
    IDs are fetched in a single ``get_foods`` batch call. Successful USDA
    matches are saved to ``NutritionCache``. A caller-supplied ``client`` is
    used as-is; otherwise ``USDAClient`` is created only when there are misses.
    USDA errors propagate to the caller; no partial batch cache writes happen
    before a failed request.
    """

    entries = _normalize_lookup_names(names)
    if not entries:
        return {}

    keys = [entry['normalized_name'] for entry in entries]
    cached_rows = {
        row.normalized_name: row
        for row in NutritionCache.objects.filter(normalized_name__in=keys)
    }

    results: dict[str, dict[str, Any]] = {}
    misses: list[dict[str, str]] = []
    for entry in entries:
        key = entry['normalized_name']
        row = cached_rows.get(key)
        if row is not None:
            results[key] = _cache_result(entry, row)
        else:
            misses.append(entry)

    if not misses:
        return results

    owns_client = client is None
    usda = USDAClient() if owns_client else client
    try:
        selected: list[tuple[dict[str, str], int]] = []
        for entry in misses:
            foods = usda.search_foods(
                entry['normalized_name'],
                page_size=USDA_SEARCH_PAGE_SIZE,
            )
            candidate_id, reason = _select_candidate(foods)
            if candidate_id is None:
                results[entry['normalized_name']] = _unmatched_result(
                    entry, reason
                )
            else:
                selected.append((entry, candidate_id))

        if selected:
            unique_ids: list[int] = []
            seen_ids: set[int] = set()
            for _entry, candidate_id in selected:
                if candidate_id not in seen_ids:
                    seen_ids.add(candidate_id)
                    unique_ids.append(candidate_id)

            fetched = usda.get_foods(unique_ids)
            foods_by_id: dict[int, Mapping[str, Any]] = {}
            for food in fetched or []:
                if not isinstance(food, Mapping):
                    continue
                fdc_id = _valid_fdc_id(food.get('fdc_id'))
                if fdc_id is not None:
                    foods_by_id[fdc_id] = food

            for entry, candidate_id in selected:
                key = entry['normalized_name']
                food = foods_by_id.get(candidate_id)
                if food is None:
                    results[key] = _unmatched_result(entry, 'no_match')
                    continue

                nutrients, reason = _clean_food_nutrients(
                    food.get('nutrients')
                )
                if nutrients is None:
                    results[key] = _unmatched_result(
                        entry, reason or 'invalid_nutrients'
                    )
                    continue

                NutritionCache.objects.update_or_create(
                    normalized_name=key,
                    defaults={
                        'fdc_id': candidate_id,
                        'kcal_per_unit': nutrients['kcal'],
                        'protein_per_unit': nutrients['protein'],
                        'carbs_per_unit': nutrients['carbs'],
                        'fat_per_unit': nutrients['fat'],
                    },
                )
                results[key] = {
                    'name': entry['name'],
                    'normalized_name': key,
                    'matched': True,
                    'source': 'usda',
                    'fdc_id': candidate_id,
                    'nutrients': nutrients,
                    'reason': None,
                }
    finally:
        if owns_client:
            usda.close()

    return results


def calculate_recipe_nutrition(
    ingredients: Iterable[Mapping[str, Any]],
    *,
    servings: int = 1,
    client: Any = None,
    densities: Mapping[str, Any] | None = None,
    grams_per_piece: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Calculate per-serving nutrition for recipe ingredients.

    ``ingredients`` is an iterable of mappings with a non-empty ``name`` and an
    optional ``measure`` (for example TheMealDB's cleaned ingredient list).
    Optional ``densities`` and ``grams_per_piece`` mappings are keyed by
    normalized ingredient name and refine volume/count conversions.

    Returns ``servings``, Decimal ``totals`` and ``per_serving`` totals, an
    ``estimated`` flag, an ``unmapped`` list of excluded ingredients with
    reasons, and a per-ingredient breakdown. Estimated ingredients are included
    in totals; unmapped ingredients are excluded. USDA lookup errors propagate
    (the recipe is not partially totalled). Convert Decimals before JSON use.
    """

    if (
        isinstance(servings, bool)
        or not isinstance(servings, int)
        or servings < 1
    ):
        raise ValueError('servings must be a positive integer')
    if ingredients is None or isinstance(ingredients, (str, bytes, Mapping)):
        raise TypeError(
            'ingredients must be an iterable of ingredient mappings'
        )

    density_map = _normalize_override_map(densities, 'densities')
    piece_map = _normalize_override_map(grams_per_piece, 'grams_per_piece')

    parsed_ingredients: list[dict[str, Any]] = []
    for index, ingredient in enumerate(ingredients):
        if not isinstance(ingredient, Mapping):
            raise TypeError(
                f'Ingredient at index {index} must be a mapping'
            )
        raw_name = ingredient.get('name')
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ValueError(f'Ingredient at index {index} has no name')
        name = ' '.join(raw_name.split())
        normalized = normalize_name(name)
        if not normalized:
            raise ValueError(f'Ingredient at index {index} has no usable name')

        raw_measure = ingredient.get('measure', '')
        measure = '' if raw_measure is None else str(raw_measure).strip()
        resolution = resolve_measure(
            measure,
            density_g_per_ml=density_map.get(normalized),
            grams_per_piece=piece_map.get(normalized),
        )
        parsed_ingredients.append(
            {
                'name': name,
                'measure': measure,
                'normalized_name': normalized,
                'resolution': resolution,
            }
        )

    lookup_names: list[str] = []
    seen_names: set[str] = set()
    for item in parsed_ingredients:
        normalized = item['normalized_name']
        if item['resolution'].mapped and normalized not in seen_names:
            seen_names.add(normalized)
            lookup_names.append(item['name'])

    lookup_results = (
        lookup_nutrition(lookup_names, client=client)
        if lookup_names
        else {}
    )

    totals = {key: Decimal('0') for key in NUTRIENT_KEYS}
    entries: list[dict[str, Any]] = []
    unmapped: list[dict[str, str]] = []
    any_estimated = False

    for item in parsed_ingredients:
        name = item['name']
        measure = item['measure']
        normalized = item['normalized_name']
        resolution: ResolvedMeasure = item['resolution']
        entry: dict[str, Any] = {
            'name': name,
            'measure': measure,
            'normalized_name': normalized,
            'quantity': resolution.quantity,
            'unit': resolution.unit,
            'grams': resolution.grams,
            'status': 'unmapped',
            'reason': resolution.reason,
            'fdc_id': None,
            'source': None,
            'nutrients_per_100g': None,
            'contribution': None,
        }

        if not resolution.mapped:
            unmapped.append(
                {'name': name, 'measure': measure, 'reason': resolution.reason}
            )
            entries.append(entry)
            continue

        lookup = lookup_results.get(normalized)
        if lookup is None or not lookup.get('matched'):
            reason = (
                'no_match'
                if lookup is None
                else (lookup.get('reason') or 'no_match')
            )
            entry['reason'] = reason
            unmapped.append(
                {'name': name, 'measure': measure, 'reason': reason}
            )
            entries.append(entry)
            continue

        nutrients = lookup.get('nutrients')
        if not isinstance(nutrients, Mapping):
            reason = 'invalid_nutrients'
            entry['reason'] = reason
            unmapped.append(
                {'name': name, 'measure': measure, 'reason': reason}
            )
            entries.append(entry)
            continue

        contribution = scale_nutrients(nutrients, resolution.grams)
        entry['fdc_id'] = lookup.get('fdc_id')
        entry['source'] = lookup.get('source')
        entry['nutrients_per_100g'] = dict(nutrients)
        entry['contribution'] = contribution
        if resolution.estimated:
            entry['status'] = 'estimated'
            any_estimated = True
        else:
            entry['status'] = 'exact'
        for key in NUTRIENT_KEYS:
            totals[key] += contribution[key]
        entries.append(entry)

    return {
        'servings': servings,
        'totals': totals,
        'per_serving': per_serving(totals, servings),
        'estimated': any_estimated,
        'unmapped': unmapped,
        'ingredients': entries,
    }


def _to_decimal(value: Any, name: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ValueError(f'{name} must be a finite number')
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
        raise ValueError(f'{name} must be a finite number') from None
    if not result.is_finite():
        raise ValueError(f'{name} must be a finite number')
    return result


def _nutrient_decimal(nutrients: Mapping[str, Any], key: str) -> Decimal:
    if key not in nutrients:
        raise ValueError(f'Missing nutrient: {key}')
    value = _to_decimal(nutrients[key], key)
    if value < 0:
        raise ValueError(f'{key} must not be negative')
    return value


def _normalize_lookup_names(names: Iterable[str]) -> list[dict[str, str]]:
    if names is None or isinstance(names, (str, bytes, Mapping)):
        raise TypeError('names must be an iterable of ingredient names')

    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, raw_name in enumerate(names):
        if not isinstance(raw_name, str):
            raise TypeError(
                f'Ingredient name at index {index} must be a string'
            )
        name = ' '.join(raw_name.split())
        if not name:
            raise ValueError(
                f'Ingredient name at index {index} must not be blank'
            )
        normalized = normalize_name(name)
        if not normalized:
            raise ValueError(
                f'Ingredient name at index {index} has no usable characters'
            )
        if normalized in seen:
            continue
        seen.add(normalized)
        entries.append({'name': name, 'normalized_name': normalized})
    return entries


def _normalize_override_map(
    values: Mapping[str, Any] | None,
    label: str,
) -> dict[str, Any]:
    if values is None:
        return {}
    if not isinstance(values, Mapping):
        raise TypeError(f'{label} must be a mapping keyed by ingredient name')
    normalized: dict[str, Any] = {}
    for raw_key, value in values.items():
        if not isinstance(raw_key, str):
            raise TypeError(f'{label} keys must be ingredient name strings')
        key = normalize_name(raw_key)
        if not key:
            raise ValueError(f'{label} contains an unusable ingredient name')
        normalized[key] = value
    return normalized


def _valid_fdc_id(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        parsed = int(value.strip())
        return parsed if parsed > 0 else None
    return None


def _select_candidate(foods: Any) -> tuple[int | None, str | None]:
    if isinstance(foods, (str, bytes, Mapping)) or not isinstance(
        foods, Iterable
    ):
        return None, 'no_match'
    candidates = list(foods)
    if not candidates:
        return None, 'no_match'

    saw_without_kcal = False
    for food in candidates:
        if not isinstance(food, Mapping):
            continue
        fdc_id = _valid_fdc_id(food.get('fdc_id'))
        if fdc_id is None:
            continue
        raw_nutrients = food.get('nutrients')
        if not isinstance(raw_nutrients, Mapping):
            continue
        raw_kcal = raw_nutrients.get('kcal')
        if raw_kcal is None:
            saw_without_kcal = True
            continue
        try:
            kcal = _to_decimal(raw_kcal, 'kcal')
        except ValueError:
            saw_without_kcal = True
            continue
        if kcal < 0:
            saw_without_kcal = True
            continue
        return fdc_id, None

    if saw_without_kcal:
        return None, 'missing_kcal'
    return None, 'no_match'


def _clean_food_nutrients(
    raw: Any,
) -> tuple[dict[str, float] | None, str | None]:
    if not isinstance(raw, Mapping):
        return None, 'invalid_nutrients'

    cleaned: dict[str, float] = {}
    for key in NUTRIENT_KEYS:
        value = raw.get(key)
        if value is None:
            if key == 'kcal':
                return None, 'missing_kcal'
            return None, 'invalid_nutrients'
        try:
            number = _to_decimal(value, key)
        except ValueError:
            if key == 'kcal':
                return None, 'missing_kcal'
            return None, 'invalid_nutrients'
        if number < 0:
            return None, 'invalid_nutrients'
        try:
            converted = float(number)
        except OverflowError:
            return None, 'invalid_nutrients'
        if not math.isfinite(converted):
            return None, 'invalid_nutrients'
        cleaned[key] = converted
    return cleaned, None


def _cache_nutrients(row: NutritionCache) -> dict[str, float]:
    return {
        'kcal': float(row.kcal_per_unit),
        'protein': float(row.protein_per_unit),
        'carbs': float(row.carbs_per_unit),
        'fat': float(row.fat_per_unit),
    }


def _cache_result(
    entry: Mapping[str, str],
    row: NutritionCache,
) -> dict[str, Any]:
    return {
        'name': entry['name'],
        'normalized_name': entry['normalized_name'],
        'matched': True,
        'source': 'cache',
        'fdc_id': row.fdc_id,
        'nutrients': _cache_nutrients(row),
        'reason': None,
    }


def _unmatched_result(
    entry: Mapping[str, str],
    reason: str,
) -> dict[str, Any]:
    return {
        'name': entry['name'],
        'normalized_name': entry['normalized_name'],
        'matched': False,
        'source': None,
        'fdc_id': None,
        'nutrients': None,
        'reason': reason,
    }
