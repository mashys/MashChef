from decimal import Decimal

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from .models import EvalRun, GroceryList, NutritionCache, PantryItem, SavedRecipe


class PantryItemModelTests(TestCase):
    def test_create_item(self):
        item = PantryItem.objects.create(name='Eggs', quantity=Decimal('6'), unit='pcs')
        item.refresh_from_db()

        self.assertEqual(item.name, 'Eggs')
        self.assertEqual(item.quantity, Decimal('6.00'))
        self.assertEqual(item.unit, 'pcs')
        self.assertIsNotNone(item.updated_at)
        self.assertEqual(str(item), 'Eggs (6 pcs)')

    def test_unit_is_optional(self):
        item = PantryItem.objects.create(name='Salt', quantity=Decimal('1'))
        item.refresh_from_db()

        self.assertEqual(item.unit, '')
        self.assertEqual(str(item), 'Salt (1)')

    def test_str_includes_unit_when_set(self):
        item = PantryItem.objects.create(name='Milk', quantity=Decimal('1.5'), unit='liters')
        item.refresh_from_db()

        self.assertEqual(str(item), 'Milk (1.5 liters)')

    def test_str_keeps_fractional_quantities(self):
        item = PantryItem.objects.create(name='Rice', quantity=Decimal('100.25'), unit='g')
        item.refresh_from_db()

        self.assertEqual(str(item), 'Rice (100.25 g)')

    def test_str_trims_trailing_zeros_on_whole_numbers(self):
        for quantity, expected in (('10.00', 'Flour (10 kg)'), ('100.00', 'Flour (100 kg)')):
            with self.subTest(quantity=quantity):
                item = PantryItem.objects.create(
                    name='Flour', quantity=Decimal(quantity), unit='kg'
                )
                item.refresh_from_db()

                self.assertEqual(str(item), expected)

    def test_str_handles_whole_decimal_without_decimal_point(self):
        item = PantryItem(name='Rice', quantity=Decimal('20'), unit='g')

        self.assertEqual(str(item), 'Rice (20 g)')

    def test_str_accepts_non_decimal_quantity_before_save(self):
        self.assertEqual(str(PantryItem(name='Eggs', quantity=6, unit='pcs')), 'Eggs (6 pcs)')
        self.assertEqual(str(PantryItem(name='Milk', quantity=1.5, unit='cups')), 'Milk (1.5 cups)')
        self.assertEqual(str(PantryItem(name='Salt', quantity=1, unit=None)), 'Salt (1)')

    def test_ordering_by_name(self):
        PantryItem.objects.create(name='Zucchini', quantity=Decimal('2'), unit='pcs')
        PantryItem.objects.create(name='Apples', quantity=Decimal('3'), unit='pcs')

        names = list(PantryItem.objects.values_list('name', flat=True))
        self.assertEqual(names, ['Apples', 'Zucchini'])


class SavedRecipeModelTests(TestCase):
    def test_create_with_defaults(self):
        recipe = SavedRecipe.objects.create(
            external_recipe_id='52772',
            title='Teriyaki Chicken Casserole',
            source_name='TheMealDB',
            instructions='Cook and serve.',
        )
        recipe.refresh_from_db()

        self.assertEqual(recipe.ingredients_json, [])
        self.assertEqual(recipe.nutrition_json, {})
        self.assertEqual(recipe.servings, 1)
        self.assertIsNotNone(recipe.created_at)
        self.assertEqual(str(recipe), 'Teriyaki Chicken Casserole')

    def test_json_fields_round_trip(self):
        ingredients = [{'name': 'Chicken', 'measure': '1 lb'}]
        nutrition = {'kcal': 420.5, 'protein': 30.0}
        recipe = SavedRecipe.objects.create(
            external_recipe_id='52772',
            title='Test Recipe',
            instructions='Cook.',
            ingredients_json=ingredients,
            nutrition_json=nutrition,
            servings=4,
        )

        recipe.refresh_from_db()

        self.assertEqual(recipe.ingredients_json, ingredients)
        self.assertEqual(recipe.nutrition_json, nutrition)
        self.assertEqual(recipe.servings, 4)


class GroceryListModelTests(TestCase):
    def setUp(self):
        self.recipe = SavedRecipe.objects.create(
            external_recipe_id='52772',
            title='Teriyaki Chicken Casserole',
            instructions='Cook and serve.',
        )

    def test_create_linked_to_recipe(self):
        grocery = GroceryList.objects.create(
            recipe=self.recipe,
            items_json=[{'name': 'Soy sauce', 'quantity': '2 tbsp'}],
        )

        self.assertEqual(grocery.recipe, self.recipe)
        self.assertEqual(grocery.items_json, [{'name': 'Soy sauce', 'quantity': '2 tbsp'}])
        self.assertEqual(str(grocery), 'Grocery list for Teriyaki Chicken Casserole')
        self.assertIn(grocery, self.recipe.grocery_lists.all())

    def test_deleted_with_recipe(self):
        GroceryList.objects.create(recipe=self.recipe, items_json=[])

        self.recipe.delete()

        self.assertEqual(GroceryList.objects.count(), 0)


class NutritionCacheModelTests(TestCase):
    FIELDS = {
        'fdc_id': 171077,
        'kcal_per_unit': 165.0,
        'protein_per_unit': 31.0,
        'carbs_per_unit': 0.0,
        'fat_per_unit': 3.6,
    }

    def test_create_entry(self):
        entry = NutritionCache.objects.create(normalized_name='chicken breast', **self.FIELDS)

        self.assertEqual(entry.fdc_id, 171077)
        self.assertEqual(str(entry), 'chicken breast (165.0 kcal)')
        self.assertIsNotNone(entry.fetched_at)

    def test_normalized_name_is_unique(self):
        NutritionCache.objects.create(normalized_name='chicken breast', **self.FIELDS)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                NutritionCache.objects.create(normalized_name='chicken breast', **self.FIELDS)


class EvalRunModelTests(TestCase):
    def test_create_run(self):
        run = EvalRun.objects.create(
            model_id='Qwen/Qwen3-VL-8B-Instruct',
            pass_count=9,
            total_cases=12,
        )

        self.assertEqual(run.notes, '')
        self.assertIsNotNone(run.run_date)
        self.assertEqual(str(run), 'Qwen/Qwen3-VL-8B-Instruct: 9/12')


class AdminSiteTests(TestCase):
    MODELS = (PantryItem, SavedRecipe, GroceryList, NutritionCache, EvalRun)

    @classmethod
    def setUpTestData(cls):
        cls.superuser = get_user_model().objects.create_superuser(
            username='admin',
            email='admin@example.com',
            password='test-password-123',
        )

    def test_models_are_registered(self):
        for model in self.MODELS:
            self.assertTrue(
                admin.site.is_registered(model),
                f'{model.__name__} is not registered in admin',
            )

    def test_admin_pages_load(self):
        self.client.force_login(self.superuser)
        for model in self.MODELS:
            name = model._meta.model_name
            for page in ('changelist', 'add'):
                url = reverse(f'admin:pantry_{name}_{page}')
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200, url)
