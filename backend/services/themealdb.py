"""TheMealDB V1 recipe client with response cleanup.

The dev test key (``"1"``) is part of the URL path, not a query parameter.
The filter endpoint accepts only one ingredient per request, so
``search_by_ingredients`` makes one request per unique ingredient, ranks the
overlapping meal IDs in Python, and returns compact candidate summaries.
Full details are fetched separately by meal ID.
"""

from __future__ import annotations

from collections.abc import Iterable
import html
import re
from typing import Any

import httpx

BASE_URL = 'https://www.themealdb.com/api/json/v1'
DEFAULT_API_KEY = '1'
_MAX_INGREDIENT_SLOTS = 20

_BR_TAG_RE = re.compile(r'<br\s*/?>', re.IGNORECASE)
_EXTRA_BLANK_LINES_RE = re.compile(r'\n{3,}')


class MealDBError(Exception):
    """Raised when TheMealDB cannot be reached or returns an invalid payload."""


class TheMealDBClient:
    """Small synchronous client for the TheMealDB V1 recipe endpoints."""

    def __init__(
        self,
        api_key: str = DEFAULT_API_KEY,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 10.0,
    ) -> None:
        key = '' if api_key is None else str(api_key).strip()
        if not key:
            raise ValueError('TheMealDB API key must not be blank')
        self.api_key = key
        self._client = httpx.Client(
            base_url=f'{BASE_URL}/{key}/',
            timeout=timeout,
            transport=transport,
        )

    def __enter__(self) -> TheMealDBClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def filter_by_ingredient(self, ingredient: str) -> list[dict[str, str]]:
        """Return compact ``{id, title}`` candidates for one ingredient.

        TheMealDB returns ``{"meals": null}`` (or ``"no data found"`` in some
        versions) when nothing matches; both become an empty list.
        """

        if not isinstance(ingredient, str):
            raise TypeError('ingredient must be a string')
        query = _ingredient_query(ingredient)
        if not query:
            raise ValueError('ingredient must not be blank')
        return self._filter_by_query(query)

    def search_by_ingredients(
        self,
        ingredients: Iterable[str],
        *,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """Rank meals by how many distinct key ingredients they contain.

        Makes exactly one filter request per unique non-empty ingredient.
        Higher overlap comes first; ties keep first-seen order. Each candidate
        carries ``id``, ``title``, ``match_count``, and ``matched_ingredients``.
        """

        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError('limit must be an integer of at least 1')
        if ingredients is None or isinstance(ingredients, (str, bytes)):
            raise TypeError('ingredients must be an iterable of strings')

        queries: dict[str, str] = {}
        for ingredient in ingredients:
            if not isinstance(ingredient, str):
                raise TypeError('ingredients must be strings')
            query = _ingredient_query(ingredient)
            if not query:
                continue
            if query not in queries:
                queries[query] = ' '.join(ingredient.split())

        tallies: dict[str, dict[str, Any]] = {}
        for query, label in queries.items():
            seen_for_ingredient: set[str] = set()
            for candidate in self._filter_by_query(query):
                meal_id = candidate['id']
                if meal_id in seen_for_ingredient:
                    continue
                seen_for_ingredient.add(meal_id)
                if meal_id not in tallies:
                    tallies[meal_id] = {
                        'id': meal_id,
                        'title': candidate['title'],
                        'match_count': 0,
                        'matched_ingredients': [],
                    }
                tallies[meal_id]['matched_ingredients'].append(label)
                tallies[meal_id]['match_count'] += 1

        ranked = list(tallies.values())
        ranked.sort(key=lambda candidate: candidate['match_count'], reverse=True)
        return ranked[:limit]

    def get_recipe(self, meal_id: str | int) -> dict[str, Any] | None:
        """Fetch and clean a full meal record, or return ``None`` if unknown.

        Empty, null, and whitespace-only ingredient slots are skipped. Each
        remaining ingredient is ``{"name": ..., "measure": ...}``; the measure
        is an empty string when missing. URLs, thumbnails, tags, and other raw
        API noise are intentionally not included.
        """

        if meal_id is None or isinstance(meal_id, bool):
            raise ValueError('meal_id must not be blank')
        id_text = str(meal_id).strip()
        if not id_text:
            raise ValueError('meal_id must not be blank')

        data = self._get_json('lookup.php', {'i': id_text})
        meals = data.get('meals')
        if not isinstance(meals, list) or not meals:
            return None
        meal = meals[0]
        if not isinstance(meal, dict):
            raise MealDBError('TheMealDB returned an unexpected meal record')

        recipe_id = _clean_inline(meal.get('idMeal'))
        title = _clean_inline(meal.get('strMeal'))
        if not recipe_id or not title:
            raise MealDBError('TheMealDB returned an incomplete meal record')

        ingredients: list[dict[str, str]] = []
        for slot in range(1, _MAX_INGREDIENT_SLOTS + 1):
            name = _clean_inline(meal.get(f'strIngredient{slot}'))
            if not name:
                continue
            measure = _clean_inline(meal.get(f'strMeasure{slot}'))
            ingredients.append({'name': name, 'measure': measure})

        return {
            'id': recipe_id,
            'title': title,
            'category': _clean_inline(meal.get('strCategory')),
            'area': _clean_inline(meal.get('strArea')),
            'instructions': _clean_instructions(meal.get('strInstructions')),
            'ingredients': ingredients,
        }

    def _filter_by_query(self, query: str) -> list[dict[str, str]]:
        data = self._get_json('filter.php', {'i': query})
        meals = data.get('meals')
        if not isinstance(meals, list):
            return []

        candidates: list[dict[str, str]] = []
        for meal in meals:
            if not isinstance(meal, dict):
                continue
            meal_id = _clean_inline(meal.get('idMeal'))
            title = _clean_inline(meal.get('strMeal'))
            if not meal_id or not title:
                continue
            candidates.append({'id': meal_id, 'title': title})
        return candidates

    def _get_json(self, endpoint: str, params: dict[str, str]) -> dict[str, Any]:
        try:
            response = self._client.get(endpoint, params=params)
        except httpx.HTTPError as exc:
            raise MealDBError(
                f'TheMealDB request failed for {endpoint}: {exc}'
            ) from exc

        if response.status_code >= 400:
            raise MealDBError(
                f'TheMealDB request failed for {endpoint} '
                f'with HTTP {response.status_code}'
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise MealDBError(
                f'TheMealDB returned invalid JSON for {endpoint}'
            ) from exc
        if not isinstance(data, dict):
            raise MealDBError(
                f'TheMealDB returned an unexpected payload for {endpoint}'
            )
        return data


def _ingredient_query(ingredient: str) -> str:
    """Turn an ingredient label into TheMealDB's lowercase underscore style."""

    words = ingredient.replace('_', ' ').strip().lower().split()
    return '_'.join(words)


def _clean_inline(value: object) -> str:
    if value is None:
        return ''
    return ' '.join(html.unescape(str(value)).split())


def _clean_instructions(value: object) -> str:
    if value is None:
        return ''
    text = html.unescape(str(value))
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    text = _BR_TAG_RE.sub('\n', text)
    lines = [line.strip() for line in text.split('\n')]
    text = '\n'.join(lines)
    text = _EXTRA_BLANK_LINES_RE.sub('\n\n', text)
    return text.strip()
