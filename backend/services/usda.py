"""USDA FoodData Central V1 client and nutrient extraction.

The API key is read from ``USDA_API_KEY`` in the repo-root ``.env`` (real
environment variables win because ``override=False``). Tests pass an explicit
``api_key`` and an ``httpx.MockTransport`` so they never need a key or network.

Nutrient values returned by this module are **per 100 g** of food, which is the
standard ``NutritionCache`` basis. Energy is only accepted from rows whose unit
is kcal; kJ rows are always ignored.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import math
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
import httpx

ENV_PATH = Path(__file__).resolve().parents[2] / '.env'
load_dotenv(ENV_PATH, override=False)

BASE_URL = 'https://api.nal.usda.gov/fdc/v1'
DEFAULT_DATA_TYPES = ('Foundation', 'SR Legacy')
BATCH_SIZE = 20
_PLACEHOLDER_KEYS = frozenset({'your-usda-api-key-here'})
_MACRO_KEYS = ('protein', 'carbs', 'fat')


class USDAError(Exception):
    """Base class for all USDA FoodData Central client errors."""


class USDAConfigError(USDAError):
    """Raised when ``USDA_API_KEY`` is missing, blank, or still a placeholder."""


class USDARequestError(USDAError):
    """Raised when a FoodData Central request fails or returns bad data."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class USDARateLimitError(USDARequestError):
    """Raised on HTTP 429, with ``retry_after`` parsed from the header if any."""

    def __init__(
        self,
        message: str,
        *,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message, status_code=429)
        self.retry_after = retry_after


class USDAClient:
    """Synchronous client for FoodData Central search and batch food lookups."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 10.0,
    ) -> None:
        key = os.environ.get('USDA_API_KEY', '') if api_key is None else api_key
        key = '' if key is None else str(key).strip()
        if not key or key.casefold() in _PLACEHOLDER_KEYS:
            raise USDAConfigError(
                'USDA_API_KEY is missing or still the placeholder value. '
                'Add a free api.data.gov key to .env before calling '
                'USDA FoodData Central.'
            )
        self.api_key = key
        self._client = httpx.Client(
            base_url=BASE_URL,
            timeout=timeout,
            transport=transport,
        )

    def __enter__(self) -> USDAClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def search_foods(
        self,
        query: str,
        *,
        page_size: int = 5,
    ) -> list[dict[str, Any]]:
        """Search Foundation and SR Legacy foods and return compact records."""

        if not isinstance(query, str) or not query.strip():
            raise ValueError('query must be a non-empty string')
        if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size < 1:
            raise ValueError('page_size must be a positive integer')

        body = {
            'query': query.strip(),
            'dataType': list(DEFAULT_DATA_TYPES),
            'pageSize': page_size,
            'pageNumber': 1,
        }
        data = self._request_json(
            'POST',
            'foods/search',
            params={'api_key': self.api_key},
            json=body,
        )
        if not isinstance(data, Mapping):
            raise USDARequestError(
                'USDA FoodData Central returned an unexpected payload '
                'for foods/search.'
            )
        foods = data.get('foods', [])
        if foods is None:
            foods = []
        if not isinstance(foods, list):
            raise USDARequestError(
                'USDA FoodData Central returned an unexpected foods list '
                'for foods/search.'
            )
        return [
            compact
            for food in foods
            if (compact := _compact_food(food)) is not None
        ]

    def get_foods(self, fdc_ids: Iterable[int | str]) -> list[dict[str, Any]]:
        """Batch-fetch compact food records by FDC ID.

        IDs are validated, deduplicated in first-seen order, and requested in
        chunks of at most 20 using the abridged batch endpoint. Empty input
        returns ``[]`` without making a request.
        """

        ids = _normalize_fdc_ids(fdc_ids)
        if not ids:
            return []

        foods: list[dict[str, Any]] = []
        for start in range(0, len(ids), BATCH_SIZE):
            chunk = ids[start:start + BATCH_SIZE]
            data = self._request_json(
                'GET',
                'foods',
                params={
                    'fdcIds': ','.join(str(fdc_id) for fdc_id in chunk),
                    'format': 'abridged',
                    'api_key': self.api_key,
                },
            )
            if isinstance(data, Mapping):
                data = [data]
            if not isinstance(data, list):
                raise USDARequestError(
                    'USDA FoodData Central returned an unexpected payload '
                    'for foods.'
                )
            for food in data:
                compact = _compact_food(food)
                if compact is not None:
                    foods.append(compact)
        return foods

    def _request_json(self, method: str, endpoint: str, **kwargs: Any) -> Any:
        try:
            response = self._client.request(method, endpoint, **kwargs)
        except httpx.HTTPError as exc:
            raise USDARequestError(
                f'USDA FoodData Central request failed for {endpoint}: '
                'network error or timeout.'
            ) from exc

        _raise_for_status(response, endpoint)
        try:
            return response.json()
        except ValueError as exc:
            raise USDARequestError(
                f'USDA FoodData Central returned invalid JSON for {endpoint}.'
            ) from exc


def extract_nutrients(food_nutrients: Any) -> dict[str, float | None]:
    """Extract per-100 g kcal/protein/carbs/fat from FDC nutrient rows.

    Handles both flat search rows (``nutrientId``/``nutrientName``/``value``)
    and abridged/detail rows (``number``/``name``/``amount`` or a nested
    ``nutrient`` object). Energy rows are accepted only when the unit is kcal.
    Missing macro rows become ``0.0``; a missing kcal row becomes ``None``.
    """

    energy_rows: list[tuple[int, int, float]] = []
    macro_rows: dict[str, list[tuple[int, int, float]]] = {
        key: [] for key in _MACRO_KEYS
    }

    for index, row in enumerate(_iter_nutrient_rows(food_nutrients)):
        amount = _as_float(row['amount'])
        if amount is None:
            continue
        name = row['name'].strip().lower()
        nutrient_id = row['id']
        number = row['number']
        unit = row['unit'].strip().lower()

        if _is_energy(name, nutrient_id):
            if unit != 'kcal':
                continue
            priority = _energy_priority(nutrient_id, number)
            energy_rows.append((priority, index, amount))
            continue

        for key in _MACRO_KEYS:
            priority = _macro_priority(key, nutrient_id, number, name)
            if priority is not None:
                macro_rows[key].append((priority, index, amount))
                break

    result: dict[str, float | None] = {'kcal': None}
    if energy_rows:
        energy_rows.sort(key=lambda item: (item[0], item[1]))
        result['kcal'] = energy_rows[0][2]

    for key in _MACRO_KEYS:
        candidates = macro_rows[key]
        if candidates:
            candidates.sort(key=lambda item: (item[0], item[1]))
            result[key] = candidates[0][2]
        else:
            result[key] = 0.0
    return result


def _raise_for_status(response: httpx.Response, endpoint: str) -> None:
    status = response.status_code
    if status < 400:
        return
    if status == 429:
        retry_after = _parse_retry_after(response.headers.get('Retry-After'))
        message = 'USDA FoodData Central rate limit exceeded (HTTP 429)'
        if retry_after is not None:
            message += f'; retry after {retry_after:g} seconds'
        raise USDARateLimitError(message + '.', retry_after=retry_after)
    if status in (401, 403):
        raise USDARequestError(
            f'USDA FoodData Central rejected the request for {endpoint} '
            f'(HTTP {status}); check USDA_API_KEY.',
            status_code=status,
        )
    raise USDARequestError(
        f'USDA FoodData Central request failed for {endpoint} '
        f'with HTTP {status}.',
        status_code=status,
    )


def _parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        seconds = float(text)
    except ValueError:
        return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return seconds


def _iter_nutrient_rows(food_nutrients: Any) -> Iterable[dict[str, Any]]:
    if not isinstance(food_nutrients, list):
        return
    for row in food_nutrients:
        if not isinstance(row, Mapping):
            continue
        nested = row.get('nutrient')
        if isinstance(nested, Mapping):
            nutrient_id = _as_int(nested.get('id'))
            number = _string_or_empty(
                _first_not_none(
                    nested.get('number'), row.get('nutrientNumber'), row.get('number')
                )
            )
            name = _string_or_empty(
                _first_not_none(
                    nested.get('name'), row.get('nutrientName'), row.get('name')
                )
            )
            unit = _string_or_empty(
                _first_not_none(nested.get('unitName'), row.get('unitName'))
            )
            amount = _first_not_none(row.get('amount'), row.get('value'))
        else:
            nutrient_id = _as_int(
                _first_not_none(row.get('nutrientId'), row.get('id'))
            )
            number = _string_or_empty(
                _first_not_none(row.get('nutrientNumber'), row.get('number'))
            )
            name = _string_or_empty(
                _first_not_none(row.get('nutrientName'), row.get('name'))
            )
            unit = _string_or_empty(row.get('unitName'))
            amount = _first_not_none(row.get('value'), row.get('amount'))
        yield {
            'id': nutrient_id,
            'number': number,
            'name': name,
            'unit': unit,
            'amount': amount,
        }


def _is_energy(name: str, nutrient_id: int | None) -> bool:
    return nutrient_id in (1008, 2047, 2048) or name.startswith('energy')


def _energy_priority(nutrient_id: int | None, number: str) -> int:
    if nutrient_id == 1008 or number == '208':
        return 0
    if nutrient_id == 2047 or number == '957':
        return 1
    if nutrient_id == 2048 or number == '958':
        return 2
    return 3


def _macro_priority(
    key: str,
    nutrient_id: int | None,
    number: str,
    name: str,
) -> int | None:
    if key == 'protein':
        if nutrient_id == 1003 or number == '203':
            return 0
        if name == 'protein':
            return 1
        return None
    if key == 'carbs':
        if (
            nutrient_id == 1005
            or number == '205'
            or name == 'carbohydrate, by difference'
        ):
            return 0
        if nutrient_id == 2039 or name == 'carbohydrates':
            return 1
        return None
    if key == 'fat':
        if (
            nutrient_id == 1004
            or number == '204'
            or name == 'total lipid (fat)'
        ):
            return 0
        if nutrient_id == 1085 or name in ('total fat', 'total fat (nlea)'):
            return 1
        return None
    return None


def _compact_food(food: Any) -> dict[str, Any] | None:
    if not isinstance(food, Mapping):
        return None
    fdc_id = _coerce_fdc_id(food.get('fdcId'))
    if fdc_id is None:
        return None
    return {
        'fdc_id': fdc_id,
        'description': _clean_text(food.get('description')),
        'data_type': _clean_text(food.get('dataType')),
        'nutrients': extract_nutrients(food.get('foodNutrients')),
    }


def _normalize_fdc_ids(fdc_ids: Iterable[int | str]) -> list[int]:
    if fdc_ids is None or isinstance(fdc_ids, (str, bytes)):
        raise TypeError('fdc_ids must be an iterable of IDs, not a single string')
    normalized: list[int] = []
    seen: set[int] = set()
    for raw in fdc_ids:
        if isinstance(raw, bool) or raw is None:
            raise ValueError(f'Invalid FDC ID: {raw!r}')
        if isinstance(raw, int):
            value = raw
        elif isinstance(raw, str) and raw.strip().isdigit():
            value = int(raw.strip())
        else:
            raise ValueError(f'Invalid FDC ID: {raw!r}')
        if value <= 0:
            raise ValueError(f'Invalid FDC ID: {raw!r}')
        if value not in seen:
            seen.add(value)
            normalized.append(value)
    return normalized


def _coerce_fdc_id(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        parsed = int(value.strip())
        return parsed if parsed > 0 else None
    return None


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip('+-').isdigit():
            return int(text)
    return None


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _string_or_empty(value: Any) -> str:
    return '' if value is None else str(value).strip()


def _clean_text(value: Any) -> str:
    return '' if value is None else ' '.join(str(value).split())


def _first_not_none(*values: Any) -> Any:
    for value in values:
        if value is not None:
            return value
    return None
