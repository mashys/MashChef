"""Deterministic pantry-versus-recipe ingredient matching.

Two related but distinct normalizations live here:

* ``normalize_name`` produces a stable identity for caching/searching. It keeps
  meaningful words such as ``dried`` or ``brown``.
* ``match_key`` is a deliberately conservative matching key for deciding whether
  a recipe ingredient is already in the pantry. It removes common preparation
  words, applies simple plural normalization, and ignores token order.

Matching is presence-based only: if an ingredient is in the pantry it is owned,
regardless of quantity. Quantity sufficiency is not decided here.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import unicodedata
from typing import Any

# Words that describe how an ingredient is prepared or how much is wanted,
# rather than which ingredient it is. Tokens are compared after singularizing,
# so only singular forms are needed here.
_MATCH_NOISE_WORDS = frozenset({
    # syntax / serving notes
    'a', 'an', 'the', 'of', 'for', 'to', 'taste', 'optional', 'as', 'needed',
    'serving', 'garnish',
    # preparation and cut
    'fresh', 'freshly', 'raw', 'cooked', 'chopped', 'minced', 'diced', 'ground',
    'grated', 'sliced', 'crushed', 'peeled', 'shredded', 'cubed', 'halved',
    'quartered', 'trimmed', 'rinsed', 'drained', 'softened', 'melted', 'beaten',
    'sifted', 'packed', 'divided', 'pitted', 'cored', 'seeded', 'zested',
    'finely', 'roughly', 'thinly', 'coarsely',
    # general size / state words
    'large', 'small', 'medium', 'whole', 'ripe', 'boneless', 'skinless',
    'organic',
    # common recipe count/package words
    'clove', 'sprig', 'stalk',
})

_IRREGULAR_SINGULARS = {
    'leaves': 'leaf',
    'loaves': 'loaf',
    'knives': 'knife',
    'halves': 'half',
}


def normalize_name(name: str | None) -> str:
    """Return a lowercase, punctuation-free, accent-folded name.

    Used as the stable identity for nutrition cache keys and search queries.
    It intentionally does not remove meaningful words like ``dried`` or
    ``brown``. Returns ``''`` for blank/``None`` input.
    """

    if name is None:
        return ''
    text = unicodedata.normalize('NFKD', str(name))
    text = ''.join(ch for ch in text if unicodedata.category(ch) != 'Mn')
    text = text.casefold().replace('&', ' and ')
    characters = [ch if ch.isalnum() else ' ' for ch in text]
    return ' '.join(''.join(characters).split())


def match_key(name: str | None) -> str:
    """Return a conservative matching key for pantry/recipe comparison.

    The key is the sorted, singularized, noise-filtered token set. Two names
    match only when their keys are equal, so ``chicken`` does **not** match
    ``chicken breasts`` and ``sugar`` does **not** match ``brown sugar``.
    If filtering removes every token (for example ``ground cloves``), the
    singularized tokens are kept so the name does not collapse into a generic
    empty key.
    """

    normalized = normalize_name(name)
    if not normalized:
        return ''
    tokens = [_singularize(token) for token in normalized.split()]
    meaningful = [token for token in tokens if token not in _MATCH_NOISE_WORDS]
    if not meaningful:
        meaningful = tokens
    return ' '.join(sorted(meaningful))


def diff_ingredients(
    recipe_ingredients: Iterable[Mapping[str, Any]],
    pantry_items: Iterable[Any],
) -> dict[str, list[dict[str, Any]]]:
    """Split recipe ingredients into ``owned`` and ``missing`` lists.

    Parameters
    ----------
    recipe_ingredients:
        Mappings with a non-empty ``name`` and an optional ``measure`` (for
        example the cleaned output of the TheMealDB client). Other keys are
        preserved in the result.
    pantry_items:
        ``PantryItem`` instances, mappings with a ``name`` key, or plain name
        strings.

    Returns
    -------
    dict
        ``{"owned": [...], "missing": [...]}`` in recipe order. Owned entries
        have an extra ``matched_pantry_item`` field containing the matched
        pantry name. Inputs are never mutated.
    """

    pantry_index: dict[str, str] = {}
    for index, item in enumerate(pantry_items):
        pantry_name = _pantry_item_name(item, index)
        key = match_key(pantry_name)
        if key and key not in pantry_index:
            pantry_index[key] = pantry_name

    owned: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []

    for index, ingredient in enumerate(recipe_ingredients):
        if not isinstance(ingredient, Mapping):
            raise TypeError(f'Recipe ingredient at index {index} must be a mapping')

        entry = dict(ingredient)
        name = entry.get('name')
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f'Recipe ingredient at index {index} has no name')
        name = name.strip()
        entry['name'] = name

        measure = entry.get('measure', '')
        entry['measure'] = '' if measure is None else str(measure).strip()

        key = match_key(name)
        if key and key in pantry_index:
            entry['matched_pantry_item'] = pantry_index[key]
            owned.append(entry)
        else:
            missing.append(entry)

    return {'owned': owned, 'missing': missing}


def _singularize(token: str) -> str:
    """Apply a small, deterministic English plural heuristic to one token."""

    if token in _IRREGULAR_SINGULARS:
        return _IRREGULAR_SINGULARS[token]
    if len(token) <= 3:
        return token
    if token.endswith('ies') and len(token) > 4:
        return token[:-3] + 'y'
    if token.endswith('oes') and len(token) > 4:
        return token[:-2]
    if token.endswith(('ches', 'shes', 'xes', 'zes', 'sses')):
        return token[:-2]
    if token.endswith('s') and not token.endswith(('ss', 'us', 'is')):
        return token[:-1]
    return token


def _pantry_item_name(item: Any, index: int) -> str:
    if isinstance(item, str):
        name = item
    elif isinstance(item, Mapping):
        name = item.get('name')
    else:
        name = getattr(item, 'name', None)

    if not isinstance(name, str) or not name.strip():
        raise ValueError(f'Pantry item at index {index} has no name')
    return name.strip()
