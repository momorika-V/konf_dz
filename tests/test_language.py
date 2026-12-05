"""Проверка перевода учебного языка в TOML (без запуска процесса)."""

import tomllib
import unittest
from pathlib import Path

from src.main import TranslationError, transform

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


class ValidProgramsTest(unittest.TestCase):
    """Корректные программы дают ожидаемый TOML."""

    def test_only_constants_give_empty_output(self):
        """Только константы: в выходной файл ничего не попадает."""
        self.assertEqual(transform("var A = 7;\n"), "")

    def test_root_dict(self):
        """Пары верхнего уровня становятся корневыми ключами."""
        self.assertEqual(
            transform("$[ A : 1, B : 2 ]\n"), "A = 1\nB = 2\n"
        )

    def test_trailing_comma_is_allowed(self):
        """Запятая после последней пары словаря допустима."""
        self.assertEqual(transform("$[ A : 1, ]\n"), "A = 1\n")

    def test_empty_dict(self):
        """Пустой словарь становится пустой таблицей."""
        self.assertEqual(transform("$[ A : $[ ] ]\n"), "[A]\n")

    def test_nested_dict(self):
        """Вложенные словари становятся вложенными таблицами."""
        source = "$[ A : $[ X : 1, Y : $[ Z : 2 ] ] ]\n"
        self.assertEqual(
            transform(source), "[A]\nX = 1\n\n[A.Y]\nZ = 2\n"
        )

    def test_multiple_top_dicts(self):
        """Несколько словарей верхнего уровня в одной программе."""
        source = "$[ A : 1 ]\n$[ B : $[ X : 2 ] ]\n"
        self.assertEqual(transform(source), "A = 1\n\n[B]\nX = 2\n")

    def test_single_line_comment(self):
        """Однострочный комментарий игнорируется."""
        source = "// комментарий\n$[ A : 1 ]\n"
        self.assertEqual(transform(source), "A = 1\n")

    def test_block_comment(self):
        """Блок-комментарий игнорируется, даже с токенами внутри."""
        source = (
            "(comment\n// не токен\n$[ B : 2 ]\n)\n"
            "$[ A : 1 ]\n"
        )
        self.assertEqual(transform(source), "A = 1\n")

    def test_arithmetic_operators(self):
        """Операторы +, - и * в выражениях."""
        source = "$[ S : |+ 1 2|, D : |- 5 2|, M : |* 3 4| ]\n"
        self.assertEqual(transform(source), "S = 3\nD = 3\nM = 12\n")

    def test_functions_max_pow(self):
        """Функции max и pow в выражениях."""
        source = "$[ A : |max 3 7|, B : |pow 2 10| ]\n"
        self.assertEqual(transform(source), "A = 7\nB = 1024\n")

    def test_nested_expr(self):
        """Вложенные выражения вычисляются."""
        self.assertEqual(
            transform("$[ A : |+ |+ 1 2| 3| ]\n"), "A = 6\n"
        )

    def test_expr_with_constants(self):
        """Константы используются в выражениях словаря."""
        source = "var BASE = 10;\n$[ A : |+ BASE 5|, B : |* BASE 2| ]\n"
        self.assertEqual(transform(source), "A = 15\nB = 20\n")

    def test_constant_from_constant(self):
        """Константа вычисляется из другой константы."""
        source = "var A = 2;\nvar B = |* A 3|;\n$[ C : |+ A B| ]\n"
        self.assertEqual(transform(source), "C = 8\n")

    def test_negative_result(self):
        """Выражение может дать отрицательный результат."""
        self.assertEqual(
            transform("$[ A : |- 1 5| ]\n"), "A = -4\n"
        )

    def test_example_files_are_valid_toml(self):
        """Все примеры из examples/ переводятся в валидный TOML."""
        for path in sorted(EXAMPLES.glob("*.conf")):
            source = path.read_text(encoding="utf-8")
            data = tomllib.loads(transform(source))
            self.assertTrue(data, f"пустой TOML для {path.name}")


class InvalidProgramsTest(unittest.TestCase):
    """Некорректные программы дают ошибку трансляции."""

    def assert_fails(self, source):
        """Вспомогательный метод: ожидает ошибку на вводе."""
        with self.assertRaises(TranslationError):
            transform(source)

    def test_unknown_constant(self):
        """Ссылка на необъявленную константу — ошибка."""
        self.assert_fails("$[ A : |+ NOSUCH 1| ]\n")

    def test_constant_used_before_declaration(self):
        """Использование константы до объявления — ошибка."""
        with self.assertRaises(TranslationError) as ctx:
            transform("var A = |* B 2|;\nvar B = 1;\n")
        self.assertIn("неизвестная константа", str(ctx.exception))

    def test_duplicate_constant(self):
        """Повторное объявление константы — ошибка."""
        with self.assertRaises(TranslationError) as ctx:
            transform("var A = 1;\nvar A = 2;\n")
        self.assertIn("объявлена повторно", str(ctx.exception))

    def test_dict_constant_in_expr(self):
        """Словарь нельзя подставить в арифметическое выражение."""
        with self.assertRaises(TranslationError) as ctx:
            transform("var D = $[ X : 1 ];\n$[ A : |+ D 1| ]\n")
        self.assertIn("словарь", str(ctx.exception))

    def test_duplicate_dict_key(self):
        """Повторяющийся ключ внутри словаря — ошибка."""
        self.assert_fails("$[ A : 1, A : 2 ]\n")

    def test_duplicate_root_name(self):
        """Повтор имени пары верхнего уровня — ошибка."""
        self.assert_fails("$[ A : 1 ]\n$[ A : 2 ]\n")

    def test_unclosed_dict(self):
        """Незакрытый словарь — ошибка."""
        self.assert_fails("$[ A : 1\n")

    def test_unclosed_expr(self):
        """Незакрытое выражение — ошибка."""
        self.assert_fails("$[ A : |+ 1 2 ]\n")

    def test_expr_missing_operand(self):
        """Выражение с одним операндом — ошибка."""
        self.assert_fails("$[ A : |+ 1 | ]\n")

    def test_expr_extra_operand(self):
        """Выражение с тремя операндами — ошибка."""
        self.assert_fails("$[ A : |+ 1 2 3 | ]\n")

    def test_bad_operator(self):
        """Неизвестный оператор — ошибка."""
        self.assert_fails("$[ A : |A 1 2| ]\n")

    def test_unexpected_symbol(self):
        """Лишний символ в паре словаря — ошибка."""
        self.assert_fails("$[ A : 1 @ ]\n")

    def test_lowercase_key(self):
        """Строчный ключ словаря — ошибка."""
        self.assert_fails("$[ a : 1 ]\n")

    def test_bare_name_is_not_a_value(self):
        """Одиночное имя не является значением."""
        with self.assertRaises(TranslationError) as ctx:
            transform("var A = 1;\n$[ B : A ]\n")
        self.assertIn("ожидается значение", str(ctx.exception))

    def test_var_without_semicolon(self):
        """Константа без точки с запятой — ошибка."""
        self.assert_fails("var A = 1\n")

    def test_pow_negative_exponent(self):
        """Отрицательная степень в pow — ошибка."""
        self.assert_fails("$[ A : |pow 2 |- 1 2|| ]\n")

    def test_unclosed_block_comment(self):
        """Незакрытый блок-комментарий — ошибка."""
        self.assert_fails("(comment\nтекст\n")


if __name__ == "__main__":
    unittest.main()
