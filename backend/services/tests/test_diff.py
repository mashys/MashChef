from decimal import Decimal

from django.test import SimpleTestCase

from pantry.models import PantryItem
from services.diff import diff_ingredients, match_key, normalize_name


class NormalizeNameTests(SimpleTestCase):
    def test_lowercases_and_collapses_punctuation_and_whitespace(self):
        self.assertEqual(normalize_name('  Chicken   Breast!! '), 'chicken breast')
        self.assertEqual(normalize_name('Stir-fry vegetables'), 'stir fry vegetables')
        self.assertEqual(normalize_name('chicken_breast'), 'chicken breast')
        self.assertEqual(normalize_name('Chicken (boneless)'), 'chicken boneless')

    def test_folds_accents_and_expands_ampersands(self):
        self.assertEqual(normalize_name('Jalapeño Peppers'), 'jalapeno peppers')
        self.assertEqual(normalize_name('Salt & Pepper'), 'salt and pepper')
        self.assertEqual(normalize_name('salt&pepper'), 'salt and pepper')

    def test_keeps_meaningful_words(self):
        self.assertEqual(normalize_name('Dried Basil'), 'dried basil')
        self.assertEqual(normalize_name('Brown Sugar'), 'brown sugar')

    def test_blank_and_none_return_empty_string(self):
        self.assertEqual(normalize_name(''), '')
        self.assertEqual(normalize_name('   '), '')
        self.assertEqual(normalize_name(None), '')


class MatchKeyTests(SimpleTestCase):
    def test_token_order_does_not_matter(self):
        self.assertEqual(match_key('brown sugar'), match_key('sugar brown'))
        self.assertEqual(match_key('soy sauce'), match_key('sauce soy'))

    def test_preparation_and_serving_words_are_ignored(self):
        self.assertEqual(match_key('minced garlic'), match_key('garlic'))
        self.assertEqual(match_key('fresh garlic'), match_key('garlic'))
        self.assertEqual(match_key('ground ginger'), match_key('ginger'))
        self.assertEqual(match_key('garlic cloves'), match_key('garlic'))
        self.assertEqual(match_key('salt to taste'), match_key('salt'))
        self.assertEqual(match_key('chopped fresh parsley'), match_key('parsley'))

    def test_simple_plurals_match_singulars(self):
        pairs = (
            ('eggs', 'egg'),
            ('chicken breasts', 'chicken breast'),
            ('tomatoes', 'tomato'),
            ('potatoes', 'potato'),
            ('berries', 'berry'),
            ('peaches', 'peach'),
            ('radishes', 'radish'),
            ('bay leaves', 'bay leaf'),
        )
        for plural, singular in pairs:
            with self.subTest(plural=plural, singular=singular):
                self.assertEqual(match_key(plural), match_key(singular))

    def test_conservative_non_matches(self):
        pairs = (
            ('chicken', 'chicken breasts'),
            ('sugar', 'brown sugar'),
            ('sauce', 'soy sauce'),
            ('basil', 'dried basil'),
            ('ground cloves', 'ground ginger'),
        )
        for first, second in pairs:
            with self.subTest(first=first, second=second):
                self.assertNotEqual(match_key(first), match_key(second))

    def test_all_filtered_tokens_fall_back_to_singularized_name(self):
        self.assertEqual(match_key('ground cloves'), 'clove ground')
        self.assertEqual(match_key('cloves'), 'clove')
        self.assertNotEqual(match_key('ground cloves'), match_key('clove'))
        self.assertEqual(match_key('to taste'), 'taste to')

    def test_blank_returns_empty_key(self):
        self.assertEqual(match_key(''), '')
        self.assertEqual(match_key('   '), '')
        self.assertEqual(match_key(None), '')


class DiffIngredientsTests(SimpleTestCase):
    def test_splits_owned_and_missing_in_recipe_order(self):
        recipe = [
            {'name': 'chicken breasts', 'measure': '2'},
            {'name': 'soy sauce', 'measure': '3/4 cup'},
            {'name': 'garlic', 'measure': '2 cloves'},
            {'name': 'brown rice', 'measure': '3 cups'},
        ]
        pantry = [
            {'name': 'Brown Rice', 'quantity': Decimal('1'), 'unit': 'kg'},
            {'name': 'Garlic', 'quantity': Decimal('1'), 'unit': 'head'},
            {'name': 'Chicken Breasts', 'quantity': Decimal('500'), 'unit': 'g'},
        ]

        result = diff_ingredients(recipe, pantry)

        self.assertEqual(
            [item['name'] for item in result['owned']],
            ['chicken breasts', 'garlic', 'brown rice'],
        )
        self.assertEqual(
            [item['name'] for item in result['missing']],
            ['soy sauce'],
        )
        self.assertEqual(result['missing'][0], {'name': 'soy sauce', 'measure': '3/4 cup'})
        self.assertEqual(result['owned'][0]['matched_pantry_item'], 'Chicken Breasts')
        self.assertEqual(result['owned'][1]['matched_pantry_item'], 'Garlic')
        self.assertEqual(result['owned'][2]['matched_pantry_item'], 'Brown Rice')
        self.assertEqual(result['owned'][2]['measure'], '3 cups')

    def test_normalization_rules_apply_to_matching(self):
        cases = (
            ('Egg', 'eggs'),
            ('tomato', 'Tomatoes'),
            ('ground ginger', 'Fresh Ginger'),
            ('minced garlic', 'Garlic'),
            ('bay leaves', 'bay leaf'),
            ('Soy Sauce', 'soy sauce'),
        )
        for recipe_name, pantry_name in cases:
            with self.subTest(recipe_name=recipe_name, pantry_name=pantry_name):
                result = diff_ingredients(
                    [{'name': recipe_name, 'measure': '1'}],
                    [{'name': pantry_name}],
                )
                self.assertEqual(len(result['owned']), 1)
                self.assertEqual(result['missing'], [])
                self.assertEqual(
                    result['owned'][0]['matched_pantry_item'], pantry_name
                )

    def test_conservative_matching_leaves_different_ingredients_missing(self):
        recipe = [
            {'name': 'chicken breasts', 'measure': '2'},
            {'name': 'brown sugar', 'measure': '1/4 cup'},
            {'name': 'soy sauce', 'measure': '3/4 cup'},
            {'name': 'basil', 'measure': '1 tsp'},
        ]
        pantry = ['chicken', 'sugar', 'sauce', 'dried basil']

        result = diff_ingredients(recipe, pantry)

        self.assertEqual(result['owned'], [])
        self.assertEqual(
            [item['name'] for item in result['missing']],
            ['chicken breasts', 'brown sugar', 'soy sauce', 'basil'],
        )

    def test_presence_only_ignores_pantry_quantity(self):
        recipe = [{'name': 'flour', 'measure': '3 cups'}]
        pantry = [{'name': 'flour', 'quantity': Decimal('0.01'), 'unit': 'g'}]

        result = diff_ingredients(recipe, pantry)

        self.assertEqual(len(result['owned']), 1)
        self.assertEqual(result['missing'], [])

    def test_accepts_pantry_model_instances(self):
        recipe = [{'name': 'eggs', 'measure': '3'}, {'name': 'milk', 'measure': '1 cup'}]
        pantry = [
            PantryItem(name='Eggs', quantity=Decimal('6'), unit='pcs'),
            PantryItem(name='Milk', quantity=Decimal('1'), unit='liters'),
        ]

        result = diff_ingredients(recipe, pantry)

        self.assertEqual([item['name'] for item in result['owned']], ['eggs', 'milk'])
        self.assertEqual(result['owned'][0]['matched_pantry_item'], 'Eggs')
        self.assertEqual(result['missing'], [])

    def test_empty_inputs_and_default_measure(self):
        result = diff_ingredients([{'name': 'salt'}], [])
        self.assertEqual(result['owned'], [])
        self.assertEqual(result['missing'], [{'name': 'salt', 'measure': ''}])

        result = diff_ingredients([], ['salt'])
        self.assertEqual(result, {'owned': [], 'missing': []})

    def test_does_not_mutate_inputs_and_preserves_extra_fields(self):
        recipe_item = {'name': '  eggs ', 'measure': ' 3 ', 'note': 'beaten'}
        pantry_item = {'name': 'eggs', 'quantity': Decimal('6')}
        original_recipe = dict(recipe_item)
        original_pantry = dict(pantry_item)

        result = diff_ingredients([recipe_item], [pantry_item])

        self.assertEqual(recipe_item, original_recipe)
        self.assertEqual(pantry_item, original_pantry)
        self.assertEqual(
            result['owned'][0],
            {
                'name': 'eggs',
                'measure': '3',
                'note': 'beaten',
                'matched_pantry_item': 'eggs',
            },
        )

    def test_duplicate_pantry_names_use_first_match(self):
        result = diff_ingredients(
            [{'name': 'eggs', 'measure': '2'}],
            ['Eggs', 'eggs'],
        )
        self.assertEqual(result['owned'][0]['matched_pantry_item'], 'Eggs')

    def test_blank_recipe_ingredient_name_raises(self):
        for bad_name in ('', '   ', None):
            with self.subTest(name=bad_name):
                with self.assertRaises(ValueError):
                    diff_ingredients([{'name': bad_name, 'measure': '1'}], [])

    def test_non_mapping_recipe_ingredient_raises_type_error(self):
        with self.assertRaises(TypeError):
            diff_ingredients(['eggs'], [])

    def test_blank_pantry_name_raises(self):
        for bad_item in ({'name': ''}, {'name': '   '}, '', None):
            with self.subTest(item=bad_item):
                with self.assertRaises(ValueError):
                    diff_ingredients([], [bad_item])
