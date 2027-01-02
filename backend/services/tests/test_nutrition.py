from decimal import Decimal
import json
import os
from pathlib import Path
from unittest.mock import patch

import httpx
from django.test import SimpleTestCase, TestCase

from pantry.models import NutritionCache
from services.diff import normalize_name
from services.nutrition import (
    DEFAULT_VOLUME_DENSITY_G_PER_ML,
    NUTRIENT_KEYS,
    ResolvedMeasure,
    calculate_recipe_nutrition,
    lookup_nutrition,
    per_serving,
    resolve_measure,
    scale_nutrients,
    sum_nutrition,
)
from services.units import UnitConversionError
from services.usda import USDAClient, USDAConfigError, USDARateLimitError

FIXTURES_DIR = Path(__file__).resolve().parent / 'fixtures'


def load_fixture(name):
    return json.loads((FIXTURES_DIR / name).read_text(encoding='utf-8'))


def make_food(
    fdc_id,
    *,
    description='Test food',
    kcal=100.0,
    protein=10.0,
    carbs=5.0,
    fat=2.0,
):
    return {
        'fdc_id': fdc_id,
        'description': description,
        'data_type': 'SR Legacy',
        'nutrients': {
            'kcal': kcal,
            'protein': protein,
            'carbs': carbs,
            'fat': fat,
        },
    }


class FakeUSDAClient:
    def __init__(self, search_results=None, foods=None):
        self.search_results = search_results or {}
        self.foods = {food['fdc_id']: food for food in (foods or [])}
        self.search_calls = []
        self.batch_calls = []
        self.closed = False

    def search_foods(self, query, *, page_size=5):
        self.search_calls.append((query, page_size))
        return list(self.search_results.get(query, []))

    def get_foods(self, fdc_ids):
        ids = list(fdc_ids)
        self.batch_calls.append(ids)
        return [self.foods[fdc_id] for fdc_id in ids if fdc_id in self.foods]

    def close(self):
        self.closed = True


class ExplodingUSDAClient:
    def search_foods(self, *args, **kwargs):
        raise AssertionError('USDA search should not be called')

    def get_foods(self, *args, **kwargs):
        raise AssertionError('USDA batch lookup should not be called')

    def close(self):
        raise AssertionError('USDA client should not be closed by caller')


def cache_food(
    name,
    *,
    fdc_id,
    kcal,
    protein=0.0,
    carbs=0.0,
    fat=0.0,
):
    return NutritionCache.objects.create(
        normalized_name=normalize_name(name),
        fdc_id=fdc_id,
        kcal_per_unit=kcal,
        protein_per_unit=protein,
        carbs_per_unit=carbs,
        fat_per_unit=fat,
    )


class NutritionMathTests(SimpleTestCase):
    def test_scale_nutrients_uses_decimal_and_accepts_numeric_types(self):
        scaled = scale_nutrients(
            {
                'kcal': 120,
                'protein': 22.5,
                'carbs': 0,
                'fat': '2.62',
            },
            250,
        )
        self.assertEqual(
            scaled,
            {
                'kcal': Decimal('300'),
                'protein': Decimal('56.25'),
                'carbs': Decimal('0'),
                'fat': Decimal('6.55'),
            },
        )
        for value in scaled.values():
            self.assertIsInstance(value, Decimal)

    def test_scale_nutrients_zero_grams_is_zero(self):
        scaled = scale_nutrients(
            {'kcal': 100, 'protein': 10, 'carbs': 5, 'fat': 2},
            0,
        )
        self.assertEqual(
            scaled,
            {key: Decimal('0') for key in NUTRIENT_KEYS},
        )

    def test_scale_nutrients_rejects_bad_inputs(self):
        nutrients = {'kcal': 100, 'protein': 10, 'carbs': 5, 'fat': 2}
        with self.assertRaises(TypeError):
            scale_nutrients(['not', 'a', 'mapping'], 100)
        for grams in (-1, 'abc', None, True, float('nan')):
            with self.subTest(grams=grams):
                with self.assertRaises(ValueError):
                    scale_nutrients(nutrients, grams)
        for bad in (
            {'protein': 1, 'carbs': 1, 'fat': 1},
            {'kcal': None, 'protein': 1, 'carbs': 1, 'fat': 1},
            {'kcal': -5, 'protein': 1, 'carbs': 1, 'fat': 1},
            {'kcal': 'NaN', 'protein': 1, 'carbs': 1, 'fat': 1},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    scale_nutrients(bad, 100)

    def test_sum_nutrition_adds_exact_decimals(self):
        totals = sum_nutrition(
            [
                {
                    'kcal': 0.1,
                    'protein': 0.2,
                    'carbs': Decimal('0.3'),
                    'fat': '0.4',
                },
                {
                    'kcal': Decimal('0.2'),
                    'protein': '0.1',
                    'carbs': 0,
                    'fat': 0.0,
                },
            ]
        )
        self.assertEqual(
            totals,
            {
                'kcal': Decimal('0.3'),
                'protein': Decimal('0.3'),
                'carbs': Decimal('0.3'),
                'fat': Decimal('0.4'),
            },
        )

    def test_sum_nutrition_empty_and_invalid_entries(self):
        self.assertEqual(
            sum_nutrition([]),
            {key: Decimal('0') for key in NUTRIENT_KEYS},
        )
        valid = {'kcal': 1, 'protein': 1, 'carbs': 1, 'fat': 1}
        with self.assertRaises(TypeError):
            sum_nutrition(valid)
        with self.assertRaises(TypeError):
            sum_nutrition([valid, 'bad'])
        with self.assertRaises(ValueError):
            sum_nutrition([{'kcal': 1}])
        with self.assertRaises(ValueError):
            sum_nutrition([{**valid, 'fat': -1}])

    def test_per_serving_divides_exact_totals(self):
        total = {
            'kcal': Decimal('100'),
            'protein': Decimal('10'),
            'carbs': Decimal('20'),
            'fat': Decimal('5'),
        }
        self.assertEqual(
            per_serving(total, 4),
            {
                'kcal': Decimal('25'),
                'protein': Decimal('2.5'),
                'carbs': Decimal('5'),
                'fat': Decimal('1.25'),
            },
        )
        self.assertEqual(
            per_serving(total, 3)['kcal'],
            Decimal('100') / Decimal('3'),
        )

    def test_per_serving_rejects_invalid_servings(self):
        total = {'kcal': 100, 'protein': 10, 'carbs': 5, 'fat': 2}
        for servings in (0, -1, True, 1.5, '2', None):
            with self.subTest(servings=servings):
                with self.assertRaises(ValueError):
                    per_serving(total, servings)
        with self.assertRaises(TypeError):
            per_serving(None, 2)


class ResolveMeasureTests(SimpleTestCase):
    def test_mass_measures_convert_exactly(self):
        cases = (
            ('250 g', Decimal('250')),
            ('1 kg', Decimal('1000')),
            ('8 oz', Decimal('226.796185')),
            ('1 lb', Decimal('453.59237')),
        )
        for raw, grams in cases:
            with self.subTest(raw=raw):
                resolved = resolve_measure(raw)
                self.assertIsInstance(resolved, ResolvedMeasure)
                self.assertEqual(resolved.grams, grams)
                self.assertFalse(resolved.estimated)
                self.assertEqual(resolved.status, 'exact')
                self.assertEqual(resolved.reason, 'mass')
                self.assertTrue(resolved.mapped)

    def test_volume_uses_default_density_and_is_estimated(self):
        self.assertEqual(DEFAULT_VOLUME_DENSITY_G_PER_ML, Decimal('1'))
        cases = (
            ('1 cup', Decimal('236.5882365')),
            ('2 tbsp', Decimal('29.5735295625')),
            ('1 1/2 cups', Decimal('354.88235475')),
            ('500 ml', Decimal('500')),
        )
        for raw, grams in cases:
            with self.subTest(raw=raw):
                resolved = resolve_measure(raw)
                self.assertEqual(resolved.grams, grams)
                self.assertTrue(resolved.estimated)
                self.assertEqual(resolved.status, 'estimated')
                self.assertEqual(resolved.reason, 'volume_default_density')

    def test_volume_with_explicit_density_is_still_estimated(self):
        resolved = resolve_measure('1 cup', density_g_per_ml=Decimal('0.92'))
        self.assertEqual(
            resolved.grams,
            Decimal('236.5882365') * Decimal('0.92'),
        )
        self.assertTrue(resolved.estimated)
        self.assertEqual(resolved.status, 'estimated')
        self.assertEqual(resolved.reason, 'volume_density')

    def test_count_requires_piece_weight(self):
        unmapped = resolve_measure('2 pcs')
        self.assertIsNone(unmapped.grams)
        self.assertFalse(unmapped.mapped)
        self.assertFalse(unmapped.estimated)
        self.assertEqual(unmapped.status, 'unmapped')
        self.assertEqual(unmapped.reason, 'count_without_piece_weight')
        self.assertEqual(unmapped.quantity, Decimal('2'))
        self.assertEqual(unmapped.unit, 'pcs')

        resolved = resolve_measure('2 pcs', grams_per_piece=50)
        self.assertEqual(resolved.grams, Decimal('100'))
        self.assertTrue(resolved.estimated)
        self.assertEqual(resolved.status, 'estimated')
        self.assertEqual(resolved.reason, 'count_piece_weight')

    def test_unparsed_and_unknown_units_are_unmapped(self):
        for raw in ('to taste', 'pinch', '', None, '2-3 cups', '1/0 cup'):
            with self.subTest(raw=raw):
                resolved = resolve_measure(raw)
                self.assertIsNone(resolved.grams)
                self.assertIsNone(resolved.quantity)
                self.assertIsNone(resolved.unit)
                self.assertEqual(resolved.status, 'unmapped')
                self.assertEqual(resolved.reason, 'unparsed')

        for raw in ('2 eggs', '1 (12 oz.)', '2 boneless chicken breasts'):
            with self.subTest(raw=raw):
                resolved = resolve_measure(raw)
                self.assertIsNotNone(resolved.quantity)
                self.assertIsNone(resolved.unit)
                self.assertIsNone(resolved.grams)
                self.assertEqual(resolved.status, 'unmapped')
                self.assertEqual(resolved.reason, 'unknown_unit')

    def test_invalid_density_and_piece_weight_raise(self):
        for density in (0, -1, 'NaN', 'abc'):
            with self.subTest(density=density):
                with self.assertRaises(UnitConversionError):
                    resolve_measure('1 cup', density_g_per_ml=density)
        for piece in (0, -2, 'NaN', 'abc', True):
            with self.subTest(piece=piece):
                with self.assertRaises(UnitConversionError):
                    resolve_measure('2 pcs', grams_per_piece=piece)


class LookupNutritionTests(TestCase):
    def test_cache_hit_returns_cache_values_without_client_calls(self):
        cache_food(
            'chicken breast',
            fdc_id=171077,
            kcal=165.0,
            protein=31.0,
            carbs=0.0,
            fat=3.6,
        )
        client = ExplodingUSDAClient()
        results = lookup_nutrition(['  Chicken   Breast  '], client=client)

        self.assertEqual(
            results,
            {
                'chicken breast': {
                    'name': 'Chicken Breast',
                    'normalized_name': 'chicken breast',
                    'matched': True,
                    'source': 'cache',
                    'fdc_id': 171077,
                    'nutrients': {
                        'kcal': 165.0,
                        'protein': 31.0,
                        'carbs': 0.0,
                        'fat': 3.6,
                    },
                    'reason': None,
                }
            },
        )

    def test_cache_only_lookup_never_constructs_usda_client(self):
        cache_food('salt', fdc_id=1, kcal=0.0)
        with patch(
            'services.nutrition.USDAClient',
            side_effect=AssertionError('USDAClient should not be created'),
        ):
            results = lookup_nutrition(['salt'])
        self.assertTrue(results['salt']['matched'])

    def test_misses_select_usable_candidate_and_batch_fetch_all_ids(self):
        client = FakeUSDAClient(
            search_results={
                'chicken breast': [
                    make_food(2759004, kcal=None),
                    make_food(171077, kcal=999.0),
                ],
                'soy sauce': [make_food(174277, kcal=999.0)],
            },
            foods=[
                make_food(
                    171077,
                    kcal=120.0,
                    protein=22.5,
                    carbs=0.0,
                    fat=2.62,
                ),
                make_food(
                    174277,
                    kcal=53.0,
                    protein=8.14,
                    carbs=4.93,
                    fat=0.57,
                ),
            ],
        )

        results = lookup_nutrition(
            ['Chicken Breast', 'chicken   breast', 'Soy Sauce'],
            client=client,
        )

        self.assertEqual(list(results), ['chicken breast', 'soy sauce'])
        self.assertEqual(
            client.search_calls,
            [('chicken breast', 5), ('soy sauce', 5)],
        )
        self.assertEqual(client.batch_calls, [[171077, 174277]])
        self.assertEqual(
            results['chicken breast'],
            {
                'name': 'Chicken Breast',
                'normalized_name': 'chicken breast',
                'matched': True,
                'source': 'usda',
                'fdc_id': 171077,
                'nutrients': {
                    'kcal': 120.0,
                    'protein': 22.5,
                    'carbs': 0.0,
                    'fat': 2.62,
                },
                'reason': None,
            },
        )
        self.assertEqual(
            results['soy sauce']['nutrients'],
            {
                'kcal': 53.0,
                'protein': 8.14,
                'carbs': 4.93,
                'fat': 0.57,
            },
        )
        self.assertEqual(NutritionCache.objects.count(), 2)
        row = NutritionCache.objects.get(normalized_name='chicken breast')
        self.assertEqual(row.fdc_id, 171077)
        self.assertEqual(row.kcal_per_unit, 120.0)
        self.assertEqual(row.protein_per_unit, 22.5)
        self.assertEqual(row.carbs_per_unit, 0.0)
        self.assertEqual(row.fat_per_unit, 2.62)

    def test_mixed_cache_and_miss_then_second_call_hits_cache(self):
        cache_food(
            'soy sauce',
            fdc_id=174277,
            kcal=53.0,
            protein=8.14,
            carbs=4.93,
            fat=0.57,
        )
        client = FakeUSDAClient(
            search_results={'chicken breast': [make_food(171077, kcal=120.0)]},
            foods=[
                make_food(
                    171077,
                    kcal=120.0,
                    protein=22.5,
                    carbs=0.0,
                    fat=2.62,
                )
            ],
        )
        results = lookup_nutrition(['soy sauce', 'chicken breast'], client=client)

        self.assertEqual(results['soy sauce']['source'], 'cache')
        self.assertEqual(results['chicken breast']['source'], 'usda')
        self.assertEqual(client.search_calls, [('chicken breast', 5)])
        self.assertEqual(client.batch_calls, [[171077]])

        second = lookup_nutrition(
            ['soy sauce', 'chicken breast'],
            client=ExplodingUSDAClient(),
        )
        self.assertEqual(second['soy sauce']['source'], 'cache')
        self.assertEqual(second['chicken breast']['source'], 'cache')
        self.assertEqual(
            second['chicken breast']['nutrients'],
            {
                'kcal': 120.0,
                'protein': 22.5,
                'carbs': 0.0,
                'fat': 2.62,
            },
        )

    def test_unmatched_foods_are_reported_and_not_cached(self):
        client = FakeUSDAClient(
            search_results={
                'mystery': [],
                'only kj': [make_food(999, kcal=None)],
                'dropped': [make_food(555, kcal=100.0)],
                'stale': [make_food(777, kcal=100.0)],
            },
            foods=[make_food(777, kcal=None)],
        )
        results = lookup_nutrition(
            ['mystery', 'only kj', 'dropped', 'stale'],
            client=client,
        )

        self.assertEqual(results['mystery']['matched'], False)
        self.assertEqual(results['mystery']['reason'], 'no_match')
        self.assertEqual(results['only kj']['reason'], 'missing_kcal')
        self.assertEqual(results['dropped']['reason'], 'no_match')
        self.assertEqual(results['stale']['reason'], 'missing_kcal')
        for entry in results.values():
            self.assertIsNone(entry['fdc_id'])
            self.assertIsNone(entry['nutrients'])
            self.assertIsNone(entry['source'])
        self.assertEqual(
            client.search_calls,
            [
                ('mystery', 5),
                ('only kj', 5),
                ('dropped', 5),
                ('stale', 5),
            ],
        )
        self.assertEqual(client.batch_calls, [[555, 777]])
        self.assertEqual(NutritionCache.objects.count(), 0)

    def test_empty_names_return_empty_without_client_or_database(self):
        with patch(
            'services.nutrition.USDAClient',
            side_effect=AssertionError('USDAClient should not be created'),
        ):
            self.assertEqual(lookup_nutrition([]), {})
            self.assertEqual(lookup_nutrition(iter(())), {})

    def test_invalid_names_raise_before_any_request(self):
        client = ExplodingUSDAClient()
        for value in ('chicken', None, {'chicken': 1}):
            with self.subTest(value=value):
                with self.assertRaises(TypeError):
                    lookup_nutrition(value, client=client)
        for names, error in (
            ([''], ValueError),
            (['   '], ValueError),
            (['!!!'], ValueError),
            ([123], TypeError),
            ([None], TypeError),
        ):
            with self.subTest(names=names):
                with self.assertRaises(error):
                    lookup_nutrition(names, client=client)

    def test_two_names_with_same_fdc_id_are_batched_once(self):
        client = FakeUSDAClient(
            search_results={
                'chicken': [make_food(171077, kcal=120.0)],
                'chicken breast': [make_food(171077, kcal=120.0)],
            },
            foods=[make_food(171077, kcal=120.0)],
        )
        results = lookup_nutrition(['chicken', 'chicken breast'], client=client)

        self.assertEqual(client.batch_calls, [[171077]])
        self.assertEqual(results['chicken']['fdc_id'], 171077)
        self.assertEqual(results['chicken breast']['fdc_id'], 171077)
        self.assertEqual(NutritionCache.objects.count(), 2)

    def test_overflowing_macro_is_rejected_and_not_cached(self):
        bad_food = make_food(888, kcal=100.0)
        bad_food['nutrients']['protein'] = '1e400'
        client = FakeUSDAClient(
            search_results={'huge food': [make_food(888, kcal=100.0)]},
            foods=[bad_food],
        )
        results = lookup_nutrition(['huge food'], client=client)

        self.assertFalse(results['huge food']['matched'])
        self.assertEqual(results['huge food']['reason'], 'invalid_nutrients')
        self.assertEqual(NutritionCache.objects.count(), 0)

    def test_rate_limit_error_propagates_without_partial_cache_writes(self):
        class RateLimitedClient:
            def __init__(self):
                self.search_calls = []

            def search_foods(self, query, *, page_size=5):
                self.search_calls.append(query)
                if query == 'soy sauce':
                    return [make_food(174277, kcal=53.0)]
                raise USDARateLimitError(
                    'USDA FoodData Central rate limit exceeded (HTTP 429).',
                    retry_after=12.0,
                )

            def get_foods(self, fdc_ids):
                raise AssertionError('batch lookup should not run')

        client = RateLimitedClient()
        with self.assertRaises(USDARateLimitError) as caught:
            lookup_nutrition(['soy sauce', 'chicken breast'], client=client)

        self.assertEqual(caught.exception.retry_after, 12.0)
        self.assertEqual(
            client.search_calls, ['soy sauce', 'chicken breast']
        )
        self.assertEqual(NutritionCache.objects.count(), 0)

    def test_missing_key_propagates_usda_config_error(self):
        with patch.dict(os.environ, {}, clear=True):
            calls = (
                lambda: lookup_nutrition(['chicken breast']),
                lambda: calculate_recipe_nutrition(
                    [{'name': 'Chicken Breast', 'measure': '100 g'}]
                ),
            )
            for call in calls:
                with self.subTest(call=call):
                    with self.assertRaises(USDAConfigError):
                        call()

    def test_owned_client_is_created_lazily_and_closed(self):
        fake = FakeUSDAClient(
            search_results={'chicken breast': [make_food(171077)]},
            foods=[make_food(171077, kcal=120.0)],
        )
        with patch('services.nutrition.USDAClient', return_value=fake) as client_cls:
            results = lookup_nutrition(['chicken breast'])

        client_cls.assert_called_once_with()
        self.assertTrue(fake.closed)
        self.assertEqual(fake.search_calls, [('chicken breast', 5)])
        self.assertEqual(fake.batch_calls, [[171077]])
        self.assertTrue(results['chicken breast']['matched'])

    def test_owned_client_closes_when_usda_request_fails(self):
        class FailingClient:
            def __init__(self):
                self.closed = False

            def search_foods(self, query, *, page_size=5):
                raise RuntimeError('boom')

            def close(self):
                self.closed = True

        fake = FailingClient()
        with patch('services.nutrition.USDAClient', return_value=fake):
            with self.assertRaises(RuntimeError):
                lookup_nutrition(['chicken breast'])
        self.assertTrue(fake.closed)

    def test_real_usda_client_flow_uses_saved_fixtures(self):
        search_payload = load_fixture('usda_search_chicken.json')
        batch_payload = load_fixture('usda_foods_batch.json')
        seen = {}
        secret = 'integration-secret-key'

        def handler(request):
            if request.url.path == '/fdc/v1/foods/search':
                seen['search'] = json.loads(request.content)
                seen['search_key'] = request.url.params.get('api_key')
                return httpx.Response(200, json=search_payload)
            if request.url.path == '/fdc/v1/foods':
                ids = [
                    int(value)
                    for value in request.url.params['fdcIds'].split(',')
                ]
                seen['batch_ids'] = ids
                seen['batch_key'] = request.url.params.get('api_key')
                return httpx.Response(
                    200,
                    json=[
                        food
                        for food in batch_payload
                        if food['fdcId'] in ids
                    ],
                )
            raise AssertionError(f'Unexpected request: {request.url}')

        transport = httpx.MockTransport(handler)
        with USDAClient(secret, transport=transport) as usda:
            results = lookup_nutrition(['Chicken Breast'], client=usda)

        self.assertEqual(seen['search']['query'], 'chicken breast')
        self.assertEqual(
            seen['search']['dataType'], ['Foundation', 'SR Legacy']
        )
        self.assertEqual(seen['batch_ids'], [2759004])
        self.assertEqual(seen['search_key'], secret)
        self.assertEqual(seen['batch_key'], secret)
        self.assertEqual(
            results['chicken breast']['nutrients'],
            {'kcal': 100.0, 'protein': 16.4, 'carbs': 3.1, 'fat': 2.46},
        )
        row = NutritionCache.objects.get(normalized_name='chicken breast')
        self.assertEqual(row.fdc_id, 2759004)
        self.assertEqual(row.kcal_per_unit, 100.0)


class RecipeNutritionTests(TestCase):
    def test_exact_mass_and_estimated_volume_are_summed_and_divided(self):
        cache_food(
            'chicken breast',
            fdc_id=171077,
            kcal=120.0,
            protein=22.5,
            carbs=0.0,
            fat=2.62,
        )
        cache_food(
            'olive oil',
            fdc_id=999,
            kcal=884.0,
            protein=0.0,
            carbs=0.0,
            fat=100.0,
        )
        ingredients = [
            {'name': 'Chicken Breast', 'measure': '200 g'},
            {'name': 'olive oil', 'measure': '1 tbsp'},
        ]

        result = calculate_recipe_nutrition(
            ingredients,
            servings=2,
            client=ExplodingUSDAClient(),
        )

        oil_grams = Decimal('14.78676478125')
        oil_factor = oil_grams / Decimal('100')
        chicken_contribution = {
            'kcal': Decimal('240'),
            'protein': Decimal('45'),
            'carbs': Decimal('0'),
            'fat': Decimal('5.24'),
        }
        oil_contribution = {
            'kcal': Decimal('884') * oil_factor,
            'protein': Decimal('0') * oil_factor,
            'carbs': Decimal('0') * oil_factor,
            'fat': Decimal('100') * oil_factor,
        }
        expected_totals = {
            key: chicken_contribution[key] + oil_contribution[key]
            for key in NUTRIENT_KEYS
        }
        expected_per_serving = {
            key: expected_totals[key] / Decimal(2) for key in NUTRIENT_KEYS
        }

        self.assertEqual(result['servings'], 2)
        self.assertEqual(result['totals'], expected_totals)
        self.assertEqual(result['per_serving'], expected_per_serving)
        self.assertTrue(result['estimated'])
        self.assertEqual(result['unmapped'], [])

        chicken, oil = result['ingredients']
        self.assertEqual(chicken['status'], 'exact')
        self.assertEqual(chicken['reason'], 'mass')
        self.assertEqual(chicken['grams'], Decimal('200'))
        self.assertEqual(chicken['source'], 'cache')
        self.assertEqual(chicken['fdc_id'], 171077)
        self.assertEqual(chicken['contribution'], chicken_contribution)
        self.assertEqual(
            chicken['nutrients_per_100g'],
            {'kcal': 120.0, 'protein': 22.5, 'carbs': 0.0, 'fat': 2.62},
        )

        self.assertEqual(oil['status'], 'estimated')
        self.assertEqual(oil['reason'], 'volume_default_density')
        self.assertEqual(oil['grams'], oil_grams)
        self.assertEqual(oil['contribution'], oil_contribution)
        # The input ingredient mappings are not mutated.
        self.assertEqual(
            ingredients[0],
            {'name': 'Chicken Breast', 'measure': '200 g'},
        )

    def test_density_and_piece_weight_overrides(self):
        cache_food(
            'flour',
            fdc_id=1,
            kcal=364.0,
            protein=10.3,
            carbs=76.3,
            fat=1.0,
        )
        cache_food(
            'eggs',
            fdc_id=2,
            kcal=143.0,
            protein=12.6,
            carbs=0.72,
            fat=9.51,
        )
        result = calculate_recipe_nutrition(
            [
                {'name': 'Flour', 'measure': '1 cup'},
                {'name': 'Eggs', 'measure': '2 pcs'},
            ],
            client=ExplodingUSDAClient(),
            densities={'Flour': Decimal('0.53')},
            grams_per_piece={'Eggs': 50},
        )

        flour, eggs = result['ingredients']
        expected_flour_grams = Decimal('236.5882365') * Decimal('0.53')
        self.assertEqual(flour['grams'], expected_flour_grams)
        self.assertEqual(flour['status'], 'estimated')
        self.assertEqual(flour['reason'], 'volume_density')
        self.assertEqual(
            flour['contribution']['kcal'],
            Decimal('364') * expected_flour_grams / Decimal('100'),
        )

        self.assertEqual(eggs['grams'], Decimal('100'))
        self.assertEqual(eggs['status'], 'estimated')
        self.assertEqual(eggs['reason'], 'count_piece_weight')
        self.assertEqual(
            eggs['contribution'],
            {
                'kcal': Decimal('143'),
                'protein': Decimal('12.6'),
                'carbs': Decimal('0.72'),
                'fat': Decimal('9.51'),
            },
        )
        self.assertEqual(
            result['totals']['kcal'],
            Decimal('364') * expected_flour_grams / Decimal('100')
            + Decimal('143'),
        )
        self.assertTrue(result['estimated'])

    def test_unmapped_ingredients_are_excluded_and_report_reasons(self):
        cache_food(
            'chicken breast',
            fdc_id=171077,
            kcal=120.0,
            protein=22.5,
            carbs=0.0,
            fat=2.62,
        )
        fake = FakeUSDAClient(search_results={'mystery powder': []})
        result = calculate_recipe_nutrition(
            [
                {'name': 'Chicken Breast', 'measure': '100 g'},
                {'name': 'Salt', 'measure': 'to taste'},
                {'name': 'Eggs', 'measure': '2 eggs'},
                {'name': 'Garlic', 'measure': '2 pcs'},
                {'name': 'Mystery Powder', 'measure': '1 cup'},
            ],
            servings=2,
            client=fake,
        )

        self.assertEqual(
            result['totals'],
            {
                'kcal': Decimal('120'),
                'protein': Decimal('22.5'),
                'carbs': Decimal('0'),
                'fat': Decimal('2.62'),
            },
        )
        self.assertEqual(
            result['per_serving'],
            {
                'kcal': Decimal('60'),
                'protein': Decimal('11.25'),
                'carbs': Decimal('0'),
                'fat': Decimal('1.31'),
            },
        )
        self.assertFalse(result['estimated'])
        self.assertEqual(
            result['unmapped'],
            [
                {'name': 'Salt', 'measure': 'to taste', 'reason': 'unparsed'},
                {
                    'name': 'Eggs',
                    'measure': '2 eggs',
                    'reason': 'unknown_unit',
                },
                {
                    'name': 'Garlic',
                    'measure': '2 pcs',
                    'reason': 'count_without_piece_weight',
                },
                {
                    'name': 'Mystery Powder',
                    'measure': '1 cup',
                    'reason': 'no_match',
                },
            ],
        )
        # Only the measure-resolved miss is sent to USDA.
        self.assertEqual(fake.search_calls, [('mystery powder', 5)])
        self.assertEqual(fake.batch_calls, [])

        mystery = result['ingredients'][-1]
        self.assertEqual(mystery['status'], 'unmapped')
        self.assertEqual(mystery['reason'], 'no_match')
        self.assertEqual(mystery['grams'], Decimal('236.5882365'))
        self.assertIsNone(mystery['contribution'])
        self.assertIsNone(mystery['fdc_id'])
        self.assertIsNone(mystery['source'])

    def test_duplicate_ingredient_names_lookup_once_and_both_contribute(self):
        cache_food(
            'chicken breast',
            fdc_id=171077,
            kcal=120.0,
            protein=22.5,
            carbs=0.0,
            fat=2.62,
        )
        result = calculate_recipe_nutrition(
            [
                {'name': 'Chicken Breast', 'measure': '100 g'},
                {'name': 'chicken breast', 'measure': '50 g'},
            ],
            client=ExplodingUSDAClient(),
        )

        self.assertEqual(len(result['ingredients']), 2)
        self.assertEqual(
            result['ingredients'][0]['contribution']['kcal'], Decimal('120')
        )
        self.assertEqual(
            result['ingredients'][1]['contribution']['kcal'], Decimal('60')
        )
        self.assertEqual(result['totals']['kcal'], Decimal('180'))
        self.assertEqual(result['totals']['protein'], Decimal('33.75'))
        self.assertEqual(result['unmapped'], [])

    def test_usda_rate_limit_propagates_from_recipe_calculation(self):
        class RateLimitedClient:
            def search_foods(self, query, *, page_size=5):
                raise USDARateLimitError(
                    'USDA FoodData Central rate limit exceeded (HTTP 429).',
                    retry_after=5.0,
                )

            def get_foods(self, fdc_ids):
                raise AssertionError('batch lookup should not run')

        with self.assertRaises(USDARateLimitError) as caught:
            calculate_recipe_nutrition(
                [{'name': 'Chicken Breast', 'measure': '100 g'}],
                client=RateLimitedClient(),
            )
        self.assertEqual(caught.exception.retry_after, 5.0)
        self.assertEqual(NutritionCache.objects.count(), 0)

    def test_recipe_miss_fetches_and_caches_from_usda(self):
        fake = FakeUSDAClient(
            search_results={'chicken breast': [make_food(171077, kcal=120.0)]},
            foods=[
                make_food(
                    171077,
                    kcal=120.0,
                    protein=22.5,
                    carbs=0.0,
                    fat=2.62,
                )
            ],
        )
        result = calculate_recipe_nutrition(
            [{'name': 'Chicken Breast', 'measure': '200 g'}],
            servings=2,
            client=fake,
        )

        entry = result['ingredients'][0]
        self.assertEqual(entry['status'], 'exact')
        self.assertEqual(entry['source'], 'usda')
        self.assertEqual(entry['fdc_id'], 171077)
        self.assertEqual(
            entry['contribution'],
            {
                'kcal': Decimal('240'),
                'protein': Decimal('45'),
                'carbs': Decimal('0'),
                'fat': Decimal('5.24'),
            },
        )
        self.assertEqual(
            result['per_serving'],
            {
                'kcal': Decimal('120'),
                'protein': Decimal('22.5'),
                'carbs': Decimal('0'),
                'fat': Decimal('2.62'),
            },
        )
        self.assertEqual(fake.search_calls, [('chicken breast', 5)])
        self.assertEqual(fake.batch_calls, [[171077]])
        row = NutritionCache.objects.get(normalized_name='chicken breast')
        self.assertEqual(row.fdc_id, 171077)
        self.assertEqual(row.kcal_per_unit, 120.0)

    def test_kj_only_food_is_unmapped_missing_kcal(self):
        fake = FakeUSDAClient(
            search_results={'odd food': [make_food(999001, kcal=None)]}
        )
        result = calculate_recipe_nutrition(
            [{'name': 'Odd Food', 'measure': '100 g'}],
            client=fake,
        )
        self.assertEqual(
            result['totals'],
            {key: Decimal('0') for key in NUTRIENT_KEYS},
        )
        self.assertEqual(
            result['unmapped'],
            [{'name': 'Odd Food', 'measure': '100 g', 'reason': 'missing_kcal'}],
        )
        self.assertEqual(result['ingredients'][0]['status'], 'unmapped')
        self.assertEqual(result['ingredients'][0]['reason'], 'missing_kcal')
        self.assertEqual(NutritionCache.objects.count(), 0)

    def test_empty_recipe_returns_zero_totals_without_client(self):
        result = calculate_recipe_nutrition(
            [],
            servings=3,
            client=ExplodingUSDAClient(),
        )
        zero = {key: Decimal('0') for key in NUTRIENT_KEYS}
        self.assertEqual(result['servings'], 3)
        self.assertEqual(result['totals'], zero)
        self.assertEqual(result['per_serving'], zero)
        self.assertFalse(result['estimated'])
        self.assertEqual(result['unmapped'], [])
        self.assertEqual(result['ingredients'], [])

    def test_none_measure_is_unmapped_without_error(self):
        result = calculate_recipe_nutrition(
            [{'name': 'Salt', 'measure': None}],
            client=ExplodingUSDAClient(),
        )
        self.assertEqual(
            result['unmapped'],
            [{'name': 'Salt', 'measure': '', 'reason': 'unparsed'}],
        )
        self.assertEqual(result['ingredients'][0]['measure'], '')

    def test_invalid_arguments_raise(self):
        for servings in (0, -1, True, 1.5, '2', None):
            with self.subTest(servings=servings):
                with self.assertRaises(ValueError):
                    calculate_recipe_nutrition([], servings=servings)

        for ingredients in (None, 'chicken', {'name': 'chicken'}):
            with self.subTest(ingredients=ingredients):
                with self.assertRaises(TypeError):
                    calculate_recipe_nutrition(ingredients)

        for ingredients, error in (
            ([123], TypeError),
            ([{}], ValueError),
            ([{'name': '   '}], ValueError),
            ([{'name': 123}], ValueError),
            ([{'name': '!!!'}], ValueError),
        ):
            with self.subTest(ingredients=ingredients):
                with self.assertRaises(error):
                    calculate_recipe_nutrition(ingredients)

        with self.assertRaises(TypeError):
            calculate_recipe_nutrition([], densities=['bad'])
        with self.assertRaises(ValueError):
            calculate_recipe_nutrition([], densities={'': 1})
        with self.assertRaises(TypeError):
            calculate_recipe_nutrition([], grams_per_piece={1: 50})
