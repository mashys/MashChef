from django.contrib import admin

from .models import EvalRun, GroceryList, NutritionCache, PantryItem, SavedRecipe


@admin.register(PantryItem)
class PantryItemAdmin(admin.ModelAdmin):
    list_display = ('name', 'quantity', 'unit', 'updated_at')


@admin.register(SavedRecipe)
class SavedRecipeAdmin(admin.ModelAdmin):
    list_display = ('title', 'external_recipe_id', 'source_name', 'servings', 'created_at')


@admin.register(GroceryList)
class GroceryListAdmin(admin.ModelAdmin):
    list_display = ('recipe', 'created_at')


@admin.register(NutritionCache)
class NutritionCacheAdmin(admin.ModelAdmin):
    list_display = (
        'normalized_name',
        'fdc_id',
        'kcal_per_unit',
        'protein_per_unit',
        'carbs_per_unit',
        'fat_per_unit',
        'fetched_at',
    )
    search_fields = ('normalized_name',)


@admin.register(EvalRun)
class EvalRunAdmin(admin.ModelAdmin):
    list_display = ('model_id', 'pass_count', 'total_cases', 'run_date')
