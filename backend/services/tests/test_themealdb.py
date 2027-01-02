import json
from pathlib import Path

import httpx
from django.test import SimpleTestCase

from services.themealdb import MealDBError, TheMealDBClient

FIXTURES_DIR = Path(__file__).resolve().parent / 'fixtures'


def load_fixture(name):
    return json.loads((FIXTURES_DIR / name).read_text(encoding='utf-8'))


def filter_handler(request):
    ingredient = request.url.params.get('i')
    fixture = {
        'chicken_breast': 'themealdb_filter_chicken_breast.json',
        'garlic': 'themealdb_filter_garlic.json',
    }.get(ingredient)
    if fixture is None:
        return httpx.Response(200, json={'meals': None})
    return httpx.Response(200, json=load_fixture(fixture))


CHICKEN_IDS = ['53466', '53453', '53016', '53459', '52850', '52818', '52875', '53011']
GARLIC_IDS = ['53483', '53373', '53466', '53459', '52818', '53218', '52951']


class TheMealDBFilterTests(SimpleTestCase):
    def test_filter_uses_dev_key_in_path_and_cleans_candidates(self):
        seen = {}

        def handler(request):
            seen['path'] = request.url.path
            seen['params'] = dict(request.url.params)
            response = load_fixture('themealdb_filter_chicken_breast.json')
            return httpx.Response(200, json=response)

        with TheMealDBClient(transport=httpx.MockTransport(handler)) as client:
            candidates = client.filter_by_ingredient('  Chicken   Breast  ')

        self.assertEqual(seen['path'], '/api/json/v1/1/filter.php')
        self.assertEqual(seen['params'], {'i': 'chicken_breast'})
        self.assertEqual(len(candidates), 8)
        self.assertEqual(
            candidates[0],
            {'id': '53466', 'title': 'Belgian Waterzooi Chicken'},
        )
        self.assertEqual(
            candidates[-1],
            {'id': '53011', 'title': 'Chicken Quinoa Greek Salad'},
        )
        self.assertTrue(all(set(item) == {'id', 'title'} for item in candidates))
        self.assertEqual([item['id'] for item in candidates], CHICKEN_IDS)

    def test_custom_key_is_placed_in_the_path(self):
        seen = {}

        def handler(request):
            seen['path'] = request.url.path
            return httpx.Response(200, json={'meals': None})

        with TheMealDBClient('4242', transport=httpx.MockTransport(handler)) as client:
            client.filter_by_ingredient('garlic')

        self.assertEqual(seen['path'], '/api/json/v1/4242/filter.php')

    def test_blank_key_is_rejected(self):
        for api_key in ('', '   ', None):
            with self.subTest(api_key=api_key):
                with self.assertRaises(ValueError):
                    TheMealDBClient(api_key=api_key)

    def test_no_data_responses_become_empty_list(self):
        payloads = ({'meals': None}, {'meals': 'no data found'}, {'meals': []}, {})
        for payload in payloads:
            with self.subTest(payload=payload):
                transport = httpx.MockTransport(
                    lambda request, payload=payload: httpx.Response(200, json=payload)
                )
                with TheMealDBClient(transport=transport) as client:
                    self.assertEqual(client.filter_by_ingredient('garlic'), [])

    def test_malformed_meal_entries_are_skipped(self):
        payload = {
            'meals': [
                {'idMeal': '1', 'strMeal': '  Good Meal  '},
                {'idMeal': '', 'strMeal': 'Missing ID'},
                {'idMeal': '2', 'strMeal': '   '},
                {'idMeal': '3'},
                'not-a-meal',
                None,
            ]
        }
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
        with TheMealDBClient(transport=transport) as client:
            candidates = client.filter_by_ingredient('garlic')

        self.assertEqual(candidates, [{'id': '1', 'title': 'Good Meal'}])

    def test_blank_or_non_string_ingredient_is_rejected_without_request(self):
        def handler(request):
            self.fail('No HTTP request should be made')

        with TheMealDBClient(transport=httpx.MockTransport(handler)) as client:
            for ingredient in ('', '   ', '___'):
                with self.subTest(ingredient=ingredient):
                    with self.assertRaises(ValueError):
                        client.filter_by_ingredient(ingredient)
            with self.assertRaises(TypeError):
                client.filter_by_ingredient(None)


class TheMealDBSearchTests(SimpleTestCase):
    def test_one_request_per_ingredient_and_overlap_ranking(self):
        requests = []

        def handler(request):
            requests.append(request.url.params.get('i'))
            return filter_handler(request)

        with TheMealDBClient(transport=httpx.MockTransport(handler)) as client:
            results = client.search_by_ingredients(['chicken breast', 'garlic'])

        self.assertEqual(requests, ['chicken_breast', 'garlic'])
        self.assertEqual(
            [item['id'] for item in results],
            ['53466', '53459', '52818', '53453', '53016'],
        )
        self.assertEqual([item['match_count'] for item in results], [2, 2, 2, 1, 1])
        self.assertEqual(
            results[0],
            {
                'id': '53466',
                'title': 'Belgian Waterzooi Chicken',
                'match_count': 2,
                'matched_ingredients': ['chicken breast', 'garlic'],
            },
        )
        self.assertEqual(results[3]['matched_ingredients'], ['chicken breast'])
        self.assertEqual(results[3]['match_count'], 1)

    def test_ties_keep_first_seen_order_and_limit_is_applied(self):
        def handler(request):
            return filter_handler(request)

        with TheMealDBClient(transport=httpx.MockTransport(handler)) as client:
            results = client.search_by_ingredients(
                ['chicken breast', 'garlic'], limit=20
            )
            limited = client.search_by_ingredients(
                ['chicken breast', 'garlic'], limit=1
            )

        expected_ids = [
            '53466', '53459', '52818',  # overlap 2, in first-seen order
            '53453', '53016', '52850', '52875', '53011',  # chicken only
            '53483', '53373', '53218', '52951',  # garlic only
        ]
        self.assertEqual([item['id'] for item in results], expected_ids)
        self.assertEqual(
            [item['match_count'] for item in results],
            [2, 2, 2] + [1] * 9,
        )
        self.assertEqual([item['id'] for item in limited], ['53466'])

    def test_duplicate_and_blank_ingredients_are_deduplicated(self):
        requests = []

        def handler(request):
            requests.append(request.url.params.get('i'))
            return filter_handler(request)

        with TheMealDBClient(transport=httpx.MockTransport(handler)) as client:
            results = client.search_by_ingredients(
                ['Chicken Breast', 'chicken_breast', '  ', 'GARLIC', 'garlic']
            )

        self.assertEqual(requests, ['chicken_breast', 'garlic'])
        top = results[0]
        self.assertEqual(top['id'], '53466')
        self.assertEqual(top['match_count'], 2)
        self.assertEqual(top['matched_ingredients'], ['Chicken Breast', 'GARLIC'])

    def test_empty_ingredient_list_makes_no_requests(self):
        def handler(request):
            self.fail('No HTTP request should be made')

        with TheMealDBClient(transport=httpx.MockTransport(handler)) as client:
            self.assertEqual(client.search_by_ingredients([]), [])
            self.assertEqual(client.search_by_ingredients(['', '   ']), [])

    def test_single_ingredient_returns_api_order(self):
        with TheMealDBClient(transport=httpx.MockTransport(filter_handler)) as client:
            results = client.search_by_ingredients(['garlic'], limit=20)

        self.assertEqual([item['id'] for item in results], GARLIC_IDS)
        self.assertTrue(all(item['match_count'] == 1 for item in results))
        self.assertTrue(
            all(item['matched_ingredients'] == ['garlic'] for item in results)
        )

    def test_invalid_limit_and_non_string_ingredients_raise(self):
        with TheMealDBClient(transport=httpx.MockTransport(filter_handler)) as client:
            for limit in (0, -1, True, '5'):
                with self.subTest(limit=limit):
                    with self.assertRaises(ValueError):
                        client.search_by_ingredients(['garlic'], limit=limit)
            with self.assertRaises(TypeError):
                client.search_by_ingredients(['garlic', None])
            for ingredients in ('garlic', b'garlic', None):
                with self.subTest(ingredients=ingredients):
                    with self.assertRaises(TypeError):
                        client.search_by_ingredients(ingredients)


class TheMealDBRecipeTests(SimpleTestCase):
    def test_get_recipe_cleans_full_payload(self):
        seen = {}

        def handler(request):
            seen['path'] = request.url.path
            seen['params'] = dict(request.url.params)
            return httpx.Response(
                200, json=load_fixture('themealdb_lookup_52772.json')
            )

        with TheMealDBClient(transport=httpx.MockTransport(handler)) as client:
            recipe = client.get_recipe(52772)

        self.assertEqual(seen['path'], '/api/json/v1/1/lookup.php')
        self.assertEqual(seen['params'], {'i': '52772'})
        self.assertEqual(
            set(recipe),
            {'id', 'title', 'category', 'area', 'instructions', 'ingredients'},
        )
        self.assertEqual(recipe['id'], '52772')
        self.assertEqual(recipe['title'], 'Teriyaki Chicken Casserole')
        self.assertEqual(recipe['category'], 'Chicken')
        self.assertEqual(recipe['area'], 'Japanese')
        self.assertNotIn('\r', recipe['instructions'])
        self.assertTrue(recipe['instructions'].startswith('Preheat oven to 350° F.'))
        self.assertTrue(recipe['instructions'].endswith('Enjoy!'))
        self.assertEqual(len(recipe['instructions'].split('\n')), 6)
        self.assertEqual(
            recipe['ingredients'],
            [
                {'name': 'soy sauce', 'measure': '3/4 cup'},
                {'name': 'water', 'measure': '1/2 cup'},
                {'name': 'brown sugar', 'measure': '1/4 cup'},
                {'name': 'ground ginger', 'measure': '1/2 teaspoon'},
                {'name': 'minced garlic', 'measure': '1/2 teaspoon'},
                {'name': 'cornstarch', 'measure': '4 Tablespoons'},
                {'name': 'chicken breasts', 'measure': '2'},
                {'name': 'stir-fry vegetables', 'measure': '1 (12 oz.)'},
                {'name': 'brown rice', 'measure': '3 cups'},
            ],
        )

    def test_null_blank_missing_slots_and_html_are_handled(self):
        transport = httpx.MockTransport(
            lambda request: httpx.Response(
                200, json=load_fixture('themealdb_lookup_edge_slots.json')
            )
        )
        with TheMealDBClient(transport=transport) as client:
            recipe = client.get_recipe('90001')

        self.assertEqual(recipe['id'], '90001')
        self.assertEqual(recipe['title'], 'Test & Meal')
        self.assertEqual(recipe['category'], '')
        self.assertEqual(recipe['area'], 'Testland')
        self.assertEqual(
            recipe['instructions'],
            'First step.\nSecond step.\n\nThird & final step.',
        )
        self.assertEqual(
            recipe['ingredients'],
            [
                {'name': 'Chicken', 'measure': '200 g'},
                {'name': 'Garlic', 'measure': ''},
                {'name': 'Salt', 'measure': ''},
            ],
        )

    def test_unknown_meal_returns_none(self):
        for payload in ({'meals': None}, {'meals': []}, {'meals': 'no data found'}):
            with self.subTest(payload=payload):
                transport = httpx.MockTransport(
                    lambda request, payload=payload: httpx.Response(200, json=payload)
                )
                with TheMealDBClient(transport=transport) as client:
                    self.assertIsNone(client.get_recipe('999999'))

    def test_incomplete_meal_record_raises(self):
        payloads = (
            {'meals': [{'idMeal': '', 'strMeal': 'No ID'}]},
            {'meals': [{'idMeal': '1', 'strMeal': '   '}]},
            {'meals': ['not-a-meal']},
        )
        for payload in payloads:
            with self.subTest(payload=payload):
                transport = httpx.MockTransport(
                    lambda request, payload=payload: httpx.Response(200, json=payload)
                )
                with TheMealDBClient(transport=transport) as client:
                    with self.assertRaises(MealDBError):
                        client.get_recipe('1')

    def test_blank_meal_id_is_rejected_without_request(self):
        def handler(request):
            self.fail('No HTTP request should be made')

        with TheMealDBClient(transport=httpx.MockTransport(handler)) as client:
            for meal_id in ('', '   ', None, True):
                with self.subTest(meal_id=meal_id):
                    with self.assertRaises(ValueError):
                        client.get_recipe(meal_id)


class TheMealDBErrorTests(SimpleTestCase):
    def test_http_error_status_raises_mealdb_error(self):
        transport = httpx.MockTransport(lambda request: httpx.Response(500, text='oops'))
        with TheMealDBClient(transport=transport) as client:
            with self.assertRaises(MealDBError) as caught:
                client.filter_by_ingredient('garlic')
        self.assertIn('HTTP 500', str(caught.exception))
        self.assertIn('filter.php', str(caught.exception))

    def test_invalid_json_and_unexpected_payload_raise(self):
        responses = (
            httpx.Response(200, text='<html>not json</html>'),
            httpx.Response(200, json=['not', 'an', 'object']),
        )
        for response in responses:
            with self.subTest(response=response):
                transport = httpx.MockTransport(lambda request, response=response: response)
                with TheMealDBClient(transport=transport) as client:
                    with self.assertRaises(MealDBError):
                        client.filter_by_ingredient('garlic')

    def test_network_error_is_wrapped(self):
        def handler(request):
            raise httpx.ConnectError('connection refused', request=request)

        with TheMealDBClient(transport=httpx.MockTransport(handler)) as client:
            with self.assertRaises(MealDBError) as caught:
                client.get_recipe('52772')

        self.assertIn('lookup.php', str(caught.exception))
