from decimal import Decimal

from django.test import SimpleTestCase

from services.units import (
    IncompatibleUnitError,
    UnitConversionError,
    UnknownUnitError,
    convert_quantity,
    normalize_unit,
    parse_measure,
    to_grams,
    unit_kind,
)


class NormalizeUnitTests(SimpleTestCase):
    def test_aliases_map_to_canonical_units(self):
        cases = {
            'Grams': 'g',
            ' gm ': 'g',
            'kilograms': 'kg',
            'OUNCES': 'oz',
            'pounds': 'lb',
            'milliliters': 'ml',
            'Litres': 'l',
            'teaspoons': 'tsp',
            'Tablespoons': 'tbsp',
            'Tbsp.': 'tbsp',
            'cups': 'cup',
            'pieces': 'pcs',
            'Whole': 'pcs',
            'ea': 'pcs',
        }
        for alias, expected in cases.items():
            with self.subTest(alias=alias):
                self.assertEqual(normalize_unit(alias), expected)

    def test_canonical_units_stay_canonical(self):
        for unit in ('g', 'kg', 'oz', 'lb', 'ml', 'l', 'tsp', 'tbsp', 'cup', 'pcs'):
            with self.subTest(unit=unit):
                self.assertEqual(normalize_unit(unit), unit)

    def test_unknown_and_blank_units_return_none(self):
        for unit in ('splash', 'fl oz', 'clove', 'handful', '', '   ', None):
            with self.subTest(unit=unit):
                self.assertIsNone(normalize_unit(unit))

    def test_unit_kind(self):
        self.assertEqual(unit_kind('grams'), 'mass')
        self.assertEqual(unit_kind('cups'), 'volume')
        self.assertEqual(unit_kind('pieces'), 'count')
        self.assertIsNone(unit_kind('pinch'))
        self.assertIsNone(unit_kind(None))


class ParseMeasureTests(SimpleTestCase):
    def assertParsed(self, raw, quantity, unit, unit_text):
        parsed = parse_measure(raw)
        self.assertEqual(parsed.raw, raw)
        self.assertEqual(parsed.quantity, quantity)
        self.assertEqual(parsed.unit, unit)
        self.assertEqual(parsed.unit_text, unit_text)
        return parsed

    def test_integer_decimal_fraction_and_mixed_numbers(self):
        self.assertParsed('2', Decimal('2'), None, '')
        self.assertParsed('1.5 cups', Decimal('1.5'), 'cup', 'cups')
        self.assertParsed('.5 cup', Decimal('0.5'), 'cup', 'cup')
        self.assertParsed('3/4 cup', Decimal('0.75'), 'cup', 'cup')
        self.assertParsed('1 1/2 cups', Decimal('1.5'), 'cup', 'cups')
        self.assertParsed('1-1/2 cups', Decimal('1.5'), 'cup', 'cups')
        self.assertParsed('1 - 1/2 cups', Decimal('1.5'), 'cup', 'cups')
        self.assertParsed('3 / 4 cup', Decimal('0.75'), 'cup', 'cup')

    def test_unicode_fractions(self):
        self.assertParsed('½ cup', Decimal('0.5'), 'cup', 'cup')
        self.assertParsed('1½ cups', Decimal('1.5'), 'cup', 'cups')
        self.assertParsed('1 ½ cups', Decimal('1.5'), 'cup', 'cups')

        parsed = parse_measure('2 ⅓ tbsp')
        self.assertEqual(parsed.quantity, Decimal('7') / Decimal('3'))
        self.assertEqual(parsed.unit, 'tbsp')
        self.assertEqual(parsed.unit_text, 'tbsp')

    def test_units_may_be_attached_or_aliased(self):
        self.assertParsed('100g', Decimal('100'), 'g', 'g')
        self.assertParsed('1/2cup', Decimal('0.5'), 'cup', 'cup')
        self.assertParsed('2 Tablespoons', Decimal('2'), 'tbsp', 'tablespoons')
        self.assertParsed('3 pcs', Decimal('3'), 'pcs', 'pcs')

    def test_unknown_unit_keeps_quantity_and_text(self):
        parsed = self.assertParsed('1 (12 oz.)', Decimal('1'), None, '(12 oz.)')
        self.assertFalse(parsed.is_parsed)
        self.assertIsNone(parsed.unit_kind)

        parsed = self.assertParsed(
            '2 boneless chicken breasts', Decimal('2'), None, 'boneless chicken breasts'
        )
        self.assertFalse(parsed.is_parsed)

    def test_unparseable_measures_return_no_quantity(self):
        for raw, unit_text in (
            ('to taste', 'to taste'),
            ('pinch', 'pinch'),
            ('a splash', 'a splash'),
            ('', ''),
            ('   ', ''),
        ):
            with self.subTest(raw=raw):
                parsed = self.assertParsed(raw, None, None, unit_text)
                self.assertFalse(parsed.is_parsed)

    def test_none_is_treated_as_blank(self):
        parsed = parse_measure(None)
        self.assertEqual(parsed.raw, '')
        self.assertIsNone(parsed.quantity)
        self.assertIsNone(parsed.unit)
        self.assertEqual(parsed.unit_text, '')
        self.assertFalse(parsed.is_parsed)

    def test_ranges_are_not_guessed(self):
        for raw in ('2-3 cups', '2 to 3 cups', '2 – 3 cups', '1/2-1 cup'):
            with self.subTest(raw=raw):
                parsed = parse_measure(raw)
                self.assertIsNone(parsed.quantity)
                self.assertIsNone(parsed.unit)
                self.assertEqual(parsed.unit_text, raw.lower())

    def test_negative_and_zero_denominator_are_not_parsed(self):
        self.assertParsed('-2 cups', None, None, '-2 cups')
        self.assertParsed('1/0 cup', None, None, '1/0 cup')
        self.assertParsed('2 1/0 cups', None, None, '2 1/0 cups')

    def test_unit_kind_property(self):
        self.assertEqual(parse_measure('3/4 cup').unit_kind, 'volume')
        self.assertEqual(parse_measure('250 g').unit_kind, 'mass')
        self.assertEqual(parse_measure('2 pcs').unit_kind, 'count')
        self.assertIsNone(parse_measure('2 eggs').unit_kind)


class ConvertQuantityTests(SimpleTestCase):
    def test_same_unit_returns_same_quantity(self):
        self.assertEqual(convert_quantity(Decimal('2'), 'cup', 'cups'), Decimal('2'))

    def test_mass_conversions(self):
        self.assertEqual(convert_quantity(1, 'kg', 'g'), Decimal('1000'))
        self.assertEqual(convert_quantity(500, 'g', 'kg'), Decimal('0.5'))
        self.assertEqual(convert_quantity(1, 'lb', 'oz'), Decimal('16'))
        self.assertEqual(convert_quantity(1, 'oz', 'g'), Decimal('28.349523125'))
        self.assertEqual(convert_quantity(Decimal('1.5'), 'lb', 'g'), Decimal('680.388555'))

    def test_volume_conversions(self):
        self.assertEqual(convert_quantity(1, 'cup', 'tbsp'), Decimal('16'))
        self.assertEqual(convert_quantity(1, 'tbsp', 'tsp'), Decimal('3'))
        self.assertEqual(convert_quantity(1, 'l', 'ml'), Decimal('1000'))
        self.assertEqual(convert_quantity(1, 'cup', 'ml'), Decimal('236.5882365'))
        self.assertEqual(convert_quantity(3, 'tsp', 'tbsp'), Decimal('1'))

    def test_count_units_convert_only_to_same_kind(self):
        self.assertEqual(convert_quantity(2, 'pieces', 'pcs'), Decimal('2'))
        with self.assertRaises(IncompatibleUnitError):
            convert_quantity(2, 'pcs', 'g')

    def test_accepts_numeric_strings_and_floats(self):
        self.assertEqual(convert_quantity('0.5', 'kg', 'g'), Decimal('500.0'))
        self.assertEqual(convert_quantity(0.5, 'cup', 'tbsp'), Decimal('8.0'))

    def test_zero_is_allowed(self):
        self.assertEqual(convert_quantity(0, 'kg', 'g'), Decimal('0'))

    def test_unknown_units_raise(self):
        with self.assertRaises(UnknownUnitError):
            convert_quantity(1, 'splash', 'g')
        with self.assertRaises(UnknownUnitError):
            convert_quantity(1, 'g', 'splash')
        with self.assertRaises(UnknownUnitError):
            convert_quantity(1, '', 'g')
        self.assertTrue(issubclass(UnknownUnitError, UnitConversionError))
        self.assertTrue(issubclass(UnknownUnitError, ValueError))

    def test_cross_family_conversions_raise(self):
        for from_unit, to_unit in (('cup', 'g'), ('g', 'ml'), ('g', 'pcs'), ('ml', 'kg')):
            with self.subTest(from_unit=from_unit, to_unit=to_unit):
                with self.assertRaises(IncompatibleUnitError):
                    convert_quantity(1, from_unit, to_unit)

    def test_invalid_quantities_raise(self):
        for quantity in (-1, 'NaN', 'Infinity', 'abc', '', True):
            with self.subTest(quantity=quantity):
                with self.assertRaises(UnitConversionError):
                    convert_quantity(quantity, 'kg', 'g')


class ToGramsTests(SimpleTestCase):
    def test_mass_converts_exactly(self):
        self.assertEqual(to_grams(250, 'grams'), Decimal('250'))
        self.assertEqual(to_grams(Decimal('0.5'), 'kg'), Decimal('500.0'))
        self.assertEqual(to_grams(1, 'lb'), Decimal('453.59237'))
        self.assertEqual(to_grams(2, 'oz'), Decimal('56.69904625'))

    def test_volume_requires_density(self):
        with self.assertRaises(IncompatibleUnitError):
            to_grams(1, 'cup')

    def test_volume_with_density(self):
        self.assertEqual(to_grams(1, 'cup', density_g_per_ml=1), Decimal('236.5882365'))
        self.assertEqual(
            to_grams(1, 'tbsp', density_g_per_ml=Decimal('0.92')),
            Decimal('14.78676478125') * Decimal('0.92'),
        )

    def test_count_and_unknown_units_never_become_grams(self):
        with self.assertRaises(IncompatibleUnitError):
            to_grams(2, 'pcs', density_g_per_ml=1)
        with self.assertRaises(UnknownUnitError):
            to_grams(2, 'pinch', density_g_per_ml=1)

    def test_invalid_density_raises(self):
        for density in (0, -1, 'NaN'):
            with self.subTest(density=density):
                with self.assertRaises(UnitConversionError):
                    to_grams(1, 'cup', density_g_per_ml=density)
