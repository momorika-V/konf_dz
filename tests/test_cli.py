"""Проверка запуска инструмента как отдельного процесса (CLI)."""

import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_cli(*args):
    """Запускает python -m src.main и возвращает результат."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    return subprocess.run(
        [sys.executable, "-m", "src.main", *args],
        cwd=ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


class CliTest(unittest.TestCase):
    """Запуск из командной строки: аргументы, коды, файлы."""

    def test_convert_demo(self):
        """Демо-пример: код 0, вывод «Готово», верный TOML."""
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "demo.toml"
            result = run_cli(
                "-i", "examples/demo.conf", "-o", str(out_path)
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Готово", result.stdout)
            with open(out_path, "rb") as handle:
                data = tomllib.load(handle)
        self.assertEqual(data["NODE"]["PORT"], 8100)
        self.assertEqual(data["NODE"]["THREADS"], 8)
        self.assertEqual(data["NODE"]["TIMEOUT"], 30)

    def test_error_goes_to_stderr_and_exit_code_1(self):
        """Ошибочный вход: текст в stderr и код возврата 1."""
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.conf"
            bad.write_text("$[ A : 1", encoding="utf-8")
            out_path = Path(tmp) / "out.toml"
            result = run_cli("-i", str(bad), "-o", str(out_path))
        self.assertEqual(result.returncode, 1)
        self.assertIn("Ошибка", result.stderr)

    def test_missing_input_file(self):
        """Нет входного файла: ошибка чтения и код возврата 1."""
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "out.toml"
            result = run_cli("-i", "nope.conf", "-o", str(out_path))
        self.assertEqual(result.returncode, 1)
        self.assertIn("не удалось прочитать", result.stderr)


if __name__ == "__main__":
    unittest.main()
