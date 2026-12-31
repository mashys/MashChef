from decimal import Decimal

from django.db import models


class PantryItem(models.Model):
    name = models.CharField(max_length=100)
    quantity = models.DecimalField(max_digits=8, decimal_places=2)
    unit = models.CharField(max_length=30, blank=True, default='')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        quantity = f'{Decimal(str(self.quantity)):f}'
        if '.' in quantity:
            quantity = quantity.rstrip('0').rstrip('.')
        amount = f'{quantity} {self.unit or ""}'.strip()
        return f'{self.name} ({amount})'


class SavedRecipe(models.Model):
    external_recipe_id = models.CharField(max_length=32)
    title = models.CharField(max_length=200)
    source_name = models.CharField(max_length=100, blank=True, default='')
    instructions = models.TextField()
    ingredients_json = models.JSONField(default=list)
    servings = models.PositiveIntegerField(default=1)
    nutrition_json = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.title


class GroceryList(models.Model):
    recipe = models.ForeignKey(
        SavedRecipe,
        on_delete=models.CASCADE,
        related_name='grocery_lists',
    )
    items_json = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'Grocery list for {self.recipe.title}'


class NutritionCache(models.Model):
    normalized_name = models.CharField(max_length=150, unique=True)
    fdc_id = models.PositiveIntegerField()
    kcal_per_unit = models.FloatField()
    protein_per_unit = models.FloatField()
    carbs_per_unit = models.FloatField()
    fat_per_unit = models.FloatField()
    fetched_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.normalized_name} ({self.kcal_per_unit} kcal)'


class EvalRun(models.Model):
    run_date = models.DateTimeField(auto_now_add=True)
    model_id = models.CharField(max_length=150)
    pass_count = models.PositiveIntegerField()
    total_cases = models.PositiveIntegerField()
    notes = models.TextField(blank=True, default='')

    class Meta:
        ordering = ['-run_date']

    def __str__(self):
        return f'{self.model_id}: {self.pass_count}/{self.total_cases}'
