import json
import os
from pathlib import Path
from unittest.mock import patch

import httpx
from django.test import SimpleTestCase

from services.usda import (
    ENV_PATH,
    USDAClient,
    USDAConfigError,
    USDAError,
    USDARateLimitError,
    USDARequestError,
    extract_nutrients,
)

FIXTURES_DIR = Path(__file__).resolve().parent / 'fixtures'
SECRET_KEY = 'super-secret-test-key'


def load_fixture(name):
    return json.loads((FIXTURES_DIR / name).read_text(encoding='utf-8'))


class USDAConfigTests(SimpleTestCase):
    def test_env_path_points_to_repo_root_env_file(self):
        self.assertEqual(ENV_PATH, Path(__file__).resolve().parents[3] / '.env')

    def test_missing_blank_and_placeholder_keys_fail_fast(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(USDAConfigError):
                USDAClient()

        for value in ('', '   ', 'your-usda-api-key-here', 'YOUR-USDA-API-KEY-HERE'):
            with self.subTest(value=value):
                with patch.dict(os.environ, {'USDA_API_KEY': value}):
                    with self.assertRaises(USDAConfigError):
                        USDAClient()

        with patch.dict(os.environ, {'USDA_API_KEY': 'env-test-key'}):
            for api_key in ('', '   ', 'your-usda-api-key-here'):
                with self.subTest(api_key=api_key):
                    with self.assertRaises(USDAConfigError):
                        USDAClient(api_key=api_key)

    def test_env_key_is_used_and_explicit_key_takes_precedence(self):
        seen_keys = []

        def handler(request):
            seen_keys.append(request.url.params.get('api_key'))
            return httpx.Response(200, json={'foods': []})

        transport = httpx.MockTransport(handler)
        with patch.dict(os.environ, {'USDA_API_KEY': 'env-test-key'}):
            with USDAClient(transport=transport) as client:
                self.assertEqual(client.api_key, 'env-test-key')
                client.search_foods('chicken')
            with USDAClient(api_key='explicit-key', transport=transport) as client:
                client.search_foods('chicken')

        self.assertEqual(seen_keys, ['env-test-key', 'explicit-key'])


class USDASearchTests(SimpleTestCase):
    def test_search_foods_posts_expected_request_and_extracts_nutrients(self):
        seen = {}

        def handler(request):
            seen['method'] = request.method
            seen['path'] = request.url.path
            seen['params'] = dict(request.url.params)
            seen['body'] = json.loads(request.content)
            return httpx.Response(200, json=load_fixture('usda_search_chicken.json'))

        with USDAClient(SECRET_KEY, transport=httpx.MockTransport(handler)) as client:
            foods = client.search_foods('  chicken breast  ', page_size=2)

        self.assertEqual(seen['method'], 'POST')
        self.assertEqual(seen['path'], '/fdc/v1/foods/search')
        self.assertEqual(seen['params'], {'api_key': SECRET_KEY})
        self.assertEqual(
            seen['body'],
            {
                'query': 'chicken breast',
                'dataType': ['Foundation', 'SR Legacy'],
                'pageSize': 2,
                'pageNumber': 1,
            },
        )
        self.assertEqual(
            foods,
            [
                {
                    'fdc_id': 2759004,
                    'description': 'Lunchmeat, chicken breast, sliced',
                    'data_type': 'Foundation',
                    'nutrients': {
                        'kcal': 100.0,
                        'protein': 16.4,
                        'carbs': 3.1,
                        'fat': 2.46,
                    },
                },
                {
                    'fdc_id': 171515,
                    'description': 'Chicken breast tenders, breaded, uncooked',
                    'data_type': 'SR Legacy',
                    'nutrients': {
                        'kcal': 263.0,
                        'protein': 14.7,
                        'carbs': 15.0,
                        'fat': 15.8,
                    },
                },
            ],
        )

    def test_search_foods_skips_malformed_entries(self):
        payload = {
            'foods': [
                {'fdcId': None, 'description': 'No ID'},
                'not-a-food',
                {
                    'fdcId': 123,
                    'description': '  Minimal   food  ',
                    'dataType': 'SR Legacy',
                    'foodNutrients': [],
                },
            ]
        }
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
        with USDAClient(SECRET_KEY, transport=transport) as client:
            foods = client.search_foods('minimal')

        self.assertEqual(
            foods,
            [
                {
                    'fdc_id': 123,
                    'description': 'Minimal food',
                    'data_type': 'SR Legacy',
                    'nutrients': {'kcal': None, 'protein': 0.0, 'carbs': 0.0, 'fat': 0.0},
                }
            ],
        )

    def test_search_foods_empty_foods_list(self):
        for payload in ({'foods': []}, {'foods': None}, {}):
            with self.subTest(payload=payload):
                transport = httpx.MockTransport(
                    lambda request, payload=payload: httpx.Response(200, json=payload)
                )
                with USDAClient(SECRET_KEY, transport=transport) as client:
                    self.assertEqual(client.search_foods('nothing'), [])

    def test_search_foods_validates_arguments_without_request(self):
        def handler(request):
            self.fail('No HTTP request should be made')

        with USDAClient(SECRET_KEY, transport=httpx.MockTransport(handler)) as client:
            for query in ('', '   ', None, 42):
                with self.subTest(query=query):
                    with self.assertRaises(ValueError):
                        client.search_foods(query)
            for page_size in (0, -1, True, 1.5, '5'):
                with self.subTest(page_size=page_size):
                    with self.assertRaises(ValueError):
                        client.search_foods('chicken', page_size=page_size)

    def test_search_foods_unexpected_payloads_raise(self):
        for payload in (['not', 'an', 'object'], {'foods': 'not-a-list'}):
            with self.subTest(payload=payload):
                transport = httpx.MockTransport(
                    lambda request, payload=payload: httpx.Response(200, json=payload)
                )
                with USDAClient(SECRET_KEY, transport=transport) as client:
                    with self.assertRaises(USDARequestError):
                        client.search_foods('chicken')


class USDABatchFoodTests(SimpleTestCase):
    def test_get_foods_batches_ids_and_extracts_nutrients(self):
        seen = {}

        def handler(request):
            seen['method'] = request.method
            seen['path'] = request.url.path
            seen['params'] = dict(request.url.params)
            return httpx.Response(200, json=load_fixture('usda_foods_batch.json'))

        with USDAClient(SECRET_KEY, transport=httpx.MockTransport(handler)) as client:
            foods = client.get_foods([171077, '2759004', 174277, 171077])

        self.assertEqual(seen['method'], 'GET')
        self.assertEqual(seen['path'], '/fdc/v1/foods')
        self.assertEqual(
            seen['params'],
            {
                'fdcIds': '171077,2759004,174277',
                'format': 'abridged',
                'api_key': SECRET_KEY,
            },
        )
        self.assertEqual([food['fdc_id'] for food in foods], [171077, 2759004, 174277])
        by_id = {food['fdc_id']: food['nutrients'] for food in foods}
        self.assertEqual(
            by_id[171077],
            {'kcal': 120.0, 'protein': 22.5, 'carbs': 0.0, 'fat': 2.62},
        )
        self.assertEqual(
            by_id[2759004],
            {'kcal': 100.0, 'protein': 16.4, 'carbs': 3.1, 'fat': 2.46},
        )
        # For 174277 the kJ row appears before the kcal row in the payload.
        self.assertEqual(
            by_id[174277],
            {'kcal': 53.0, 'protein': 8.14, 'carbs': 4.93, 'fat': 0.57},
        )

    def test_get_foods_chunks_ids_and_preserves_order(self):
        seen_chunks = []

        def handler(request):
            chunk = [int(value) for value in request.url.params['fdcIds'].split(',')]
            seen_chunks.append(chunk)
            return httpx.Response(
                200,
                json=[
                    {
                        'fdcId': fdc_id,
                        'description': f'Food {fdc_id}',
                        'dataType': 'Foundation',
                        'foodNutrients': [
                            {
                                'number': '208',
                                'name': 'Energy',
                                'unitName': 'KCAL',
                                'amount': fdc_id,
                            }
                        ],
                    }
                    for fdc_id in chunk
                ],
            )

        ids = list(range(1, 42)) + [1, 2, 3, 4]
        with USDAClient(SECRET_KEY, transport=httpx.MockTransport(handler)) as client:
            foods = client.get_foods(ids)

        self.assertEqual([len(chunk) for chunk in seen_chunks], [20, 20, 1])
        self.assertEqual(seen_chunks[0], list(range(1, 21)))
        self.assertEqual(seen_chunks[1], list(range(21, 41)))
        self.assertEqual(seen_chunks[2], [41])
        self.assertEqual([food['fdc_id'] for food in foods], list(range(1, 42)))
        self.assertEqual(
            foods[0]['nutrients'],
            {'kcal': 1.0, 'protein': 0.0, 'carbs': 0.0, 'fat': 0.0},
        )

    def test_get_foods_accepts_a_single_object_response(self):
        payload = {
            'fdcId': 5,
            'description': 'Single food',
            'dataType': 'SR Legacy',
            'foodNutrients': [
                {'number': '208', 'name': 'Energy', 'unitName': 'KCAL', 'amount': 42}
            ],
        }
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
        with USDAClient(SECRET_KEY, transport=transport) as client:
            foods = client.get_foods([5])
        self.assertEqual(len(foods), 1)
        self.assertEqual(foods[0]['fdc_id'], 5)
        self.assertEqual(foods[0]['nutrients']['kcal'], 42.0)

    def test_get_foods_empty_input_makes_no_request(self):
        def handler(request):
            self.fail('No HTTP request should be made')

        with USDAClient(SECRET_KEY, transport=httpx.MockTransport(handler)) as client:
            self.assertEqual(client.get_foods([]), [])
            self.assertEqual(client.get_foods(()), [])

    def test_get_foods_rejects_invalid_ids_without_request(self):
        def handler(request):
            self.fail('No HTTP request should be made')

        with USDAClient(SECRET_KEY, transport=httpx.MockTransport(handler)) as client:
            for value in ('171077', None, 171077):
                with self.subTest(value=value):
                    with self.assertRaises(TypeError):
                        client.get_foods(value)
            for ids in ([True], [0], [-1], ['abc'], [1.5], [None], [''], [171077, 'bad']):
                with self.subTest(ids=ids):
                    with self.assertRaises(ValueError):
                        client.get_foods(ids)


class USDAExtractNutrientsTests(SimpleTestCase):
    def test_flat_search_rows_use_kcal_and_atwater_fallback(self):
        chicken = load_fixture('usda_search_chicken.json')['foods']
        self.assertEqual(
            extract_nutrients(chicken[0]['foodNutrients']),
            {'kcal': 100.0, 'protein': 16.4, 'carbs': 3.1, 'fat': 2.46},
        )
        self.assertEqual(
            extract_nutrients(chicken[1]['foodNutrients']),
            {'kcal': 263.0, 'protein': 14.7, 'carbs': 15.0, 'fat': 15.8},
        )

    def test_kj_row_before_kcal_row_is_ignored(self):
        soy = load_fixture('usda_search_soy_sauce.json')['foods']
        # 174277 has Energy kJ before Energy KCAL in this saved payload.
        self.assertEqual(
            extract_nutrients(soy[1]['foodNutrients']),
            {'kcal': 53.0, 'protein': 8.14, 'carbs': 4.93, 'fat': 0.57},
        )
        self.assertEqual(soy[1]['foodNutrients'][2]['unitName'], 'kJ')
        self.assertEqual(soy[1]['foodNutrients'][2]['value'], 222)

    def test_nested_detail_rows_handle_priority_and_units(self):
        def nested(nutrient_id, name, unit, amount):
            return {
                'nutrient': {'id': nutrient_id, 'name': name, 'unitName': unit},
                'amount': amount,
            }

        rows = [
            nested(1062, 'Energy', 'kJ', 500),
            nested(2048, 'Energy (Atwater Specific Factors)', 'kcal', 90),
            nested(2047, 'Energy (Atwater General Factors)', 'kcal', 110),
            nested(1008, 'Energy', 'kcal', 120),
            nested(1003, 'Protein', 'g', 22.5),
            nested(1005, 'Carbohydrate, by difference', 'g', 0),
            nested(1004, 'Total lipid (fat)', 'g', 2.62),
        ]
        self.assertEqual(
            extract_nutrients(rows),
            {'kcal': 120.0, 'protein': 22.5, 'carbs': 0.0, 'fat': 2.62},
        )
        without_1008 = rows[1:3] + rows[4:]
        self.assertEqual(extract_nutrients(without_1008)['kcal'], 110.0)
        only_2048 = rows[1:2] + rows[4:]
        self.assertEqual(extract_nutrients(only_2048)['kcal'], 90.0)

    def test_kj_only_food_returns_none_kcal(self):
        food = load_fixture('usda_foods_kj_only.json')[0]
        self.assertEqual(
            extract_nutrients(food['foodNutrients']),
            {'kcal': None, 'protein': 5.0, 'carbs': 10.0, 'fat': 2.0},
        )

    def test_missing_macros_default_to_zero_and_bad_values_are_skipped(self):
        rows = [
            {'nutrientId': 1008, 'nutrientName': 'Energy', 'unitName': ' KCAL ', 'value': 50},
            {'nutrientId': 1006, 'nutrientName': 'Ash', 'unitName': 'G', 'value': 1.0},
            {'nutrientId': 1003, 'nutrientName': 'Protein', 'unitName': 'G', 'value': 'bad'},
            {'nutrientId': 1003, 'nutrientName': 'Protein', 'unitName': 'G', 'value': 5},
            {'nutrientId': 1004, 'nutrientName': 'Total lipid (fat)', 'unitName': 'G', 'value': float('nan')},
            {'nutrientId': 1005, 'nutrientName': 'Carbohydrate, by difference', 'unitName': 'G', 'value': None},
        ]
        self.assertEqual(
            extract_nutrients(rows),
            {'kcal': 50.0, 'protein': 5.0, 'carbs': 0.0, 'fat': 0.0},
        )

    def test_empty_or_malformed_nutrient_payload_is_all_zero(self):
        for payload in (None, [], 'bad', [None, 'bad', {'nutrient': 'bad'}]):
            with self.subTest(payload=payload):
                self.assertEqual(
                    extract_nutrients(payload),
                    {'kcal': None, 'protein': 0.0, 'carbs': 0.0, 'fat': 0.0},
                )


class USDAErrorTests(SimpleTestCase):
    def test_429_raises_clean_rate_limit_error_with_retry_after(self):
        transport = httpx.MockTransport(
            lambda request: httpx.Response(429, headers={'Retry-After': '30'})
        )
        with USDAClient(SECRET_KEY, transport=transport) as client:
            with self.assertRaises(USDARateLimitError) as caught:
                client.search_foods('chicken')

        exc = caught.exception
        self.assertEqual(exc.status_code, 429)
        self.assertEqual(exc.retry_after, 30.0)
        self.assertIn('429', str(exc))
        self.assertIn('30', str(exc))
        self.assertNotIn(SECRET_KEY, str(exc))
        self.assertIsInstance(exc, USDARequestError)
        self.assertIsInstance(exc, USDAError)

    def test_429_without_usable_retry_after_header(self):
        for headers in ({}, {'Retry-After': 'later'}, {'Retry-After': '-5'}):
            with self.subTest(headers=headers):
                transport = httpx.MockTransport(
                    lambda request, headers=headers: httpx.Response(429, headers=headers)
                )
                with USDAClient(SECRET_KEY, transport=transport) as client:
                    with self.assertRaises(USDARateLimitError) as caught:
                        client.get_foods([171077])
                self.assertIsNone(caught.exception.retry_after)
                self.assertIn('429', str(caught.exception))
                self.assertNotIn(SECRET_KEY, str(caught.exception))

    def test_auth_and_server_errors_are_clean_and_do_not_leak_key(self):
        for status, expected in ((401, 'check USDA_API_KEY'), (403, 'check USDA_API_KEY'), (500, 'HTTP 500')):
            with self.subTest(status=status):
                transport = httpx.MockTransport(
                    lambda request, status=status: httpx.Response(status, text='error')
                )
                with USDAClient(SECRET_KEY, transport=transport) as client:
                    with self.assertRaises(USDARequestError) as caught:
                        client.search_foods('chicken')
                exc = caught.exception
                self.assertNotIsInstance(exc, USDARateLimitError)
                self.assertEqual(exc.status_code, status)
                self.assertIn(expected, str(exc))
                self.assertNotIn(SECRET_KEY, str(exc))

    def test_network_errors_are_wrapped_without_leaking_key(self):
        def handler(request):
            raise httpx.ConnectError('connection refused', request=request)

        with USDAClient(SECRET_KEY, transport=httpx.MockTransport(handler)) as client:
            with self.assertRaises(USDARequestError) as caught:
                client.get_foods([171077])

        self.assertIn('network error or timeout', str(caught.exception))
        self.assertIn('foods', str(caught.exception))
        self.assertNotIn(SECRET_KEY, str(caught.exception))

    def test_invalid_json_and_unexpected_payloads_raise(self):
        responses = (
            (httpx.Response(200, text='<html>not json</html>'), 'foods/search'),
            (httpx.Response(200, json='just a string'), 'foods/search'),
        )
        for response, endpoint in responses:
            with self.subTest(response=response, endpoint=endpoint):
                transport = httpx.MockTransport(lambda request, response=response: response)
                with USDAClient(SECRET_KEY, transport=transport) as client:
                    with self.assertRaises(USDARequestError) as caught:
                        client.search_foods('chicken')
                self.assertIn(endpoint, str(caught.exception))

        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, json='not a list or object')
        )
        with USDAClient(SECRET_KEY, transport=transport) as client:
            with self.assertRaises(USDARequestError):
                client.get_foods([171077])
