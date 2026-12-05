"""Конвертер учебного конфигурационного языка (вариант 22).

Читает файл с конфигурацией, на этапе трансляции вычисляет
константные выражения и записывает результат в файл в формате
TOML. Синтаксический анализ выполняется библиотекой pyparsing
(специализированный инструмент синтаксического разбора).
Ошибки сообщаются на stderr со строкой и столбцом, код
возврата — 1.
"""

import argparse
import os
import re
import sys
from dataclasses import dataclass

from pyparsing import (
    Forward,
    Keyword,
    Literal,
    Optional,
    ParseException,
    Regex,
    Suppress,
    Word,
    ZeroOrMore,
    nums,
)

EXIT_OK = 0
EXIT_ERROR = 1
DEFAULT_INPUT = "examples/demo.conf"
DEFAULT_OUTPUT = "out/demo.toml"
UPPER_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
MIN_POW_DEGREE = 0
START_POS = 0
MAX_FOUND_LEN = 10


class TranslationError(Exception):
    """Ошибка трансляции: синтаксис, имена или значения."""


@dataclass
class Number:
    """Целое число из входного текста."""

    value: int
    line: int
    column: int


@dataclass
class NameRef:
    """Ссылка на константу внутри выражения."""

    name: str
    line: int
    column: int


@dataclass
class DictNode:
    """Словарь: список пар «ключ, узел-значение»."""

    entries: list
    line: int
    column: int


@dataclass
class Expr:
    """Константное выражение в префиксной форме."""

    op: str
    operands: list
    line: int
    column: int


@dataclass
class VarDecl:
    """Объявление константы: var ИМЯ = значение;."""

    name: str
    value: object
    line: int
    column: int


@dataclass
class Model:
    """Модель для вывода: корневые ключи и TOML-таблицы."""

    scalars: list
    tables: list


def position_in(source, index):
    """Возвращает (строка, столбец) для смещения в тексте."""
    line = source.count("\n", 0, index) + 1
    column = index - source.rfind("\n", 0, index)
    return line, column


def found_text(exc_text):
    """Найденный текст из служебного сообщения pyparsing.

    Формат сообщения: "Expected X, found Y  (at char N),
    (line:L, col:C)"; в конце текста found отсутствует
    или равен "end of text" — считаем его пустым.
    """
    if ", found " not in exc_text:
        return ""
    found = exc_text.split(", found ", 1)[1]
    found = found.split("  (at char", 1)[0].strip()
    if found == "end of text":
        return ""
    return found


def explain_unclosed(expected):
    """Текст ошибки в конце текста: что именно не закрыто."""
    messages = {
        "']'": "не закрыт словарь: отсутствует ]",
        "';'": "после значения константы ожидается ;",
        "'|'": "не закрыто выражение: отсутствует |",
        "':'": "после ключа словаря ожидается :",
    }
    if expected in messages:
        return messages[expected]
    return f"синтаксическая ошибка: ожидалось {expected}"


def explain_rule_expected(expected, found):
    """Читаемый текст для служебного дампа правила pyparsing."""
    if "'var'" in expected:
        message = "ожидается var или словарь $["
    else:
        message = "ожидается значение: число, словарь или выражение"
    if found and len(found) <= MAX_FOUND_LEN:
        message += f", найдено {found}"
    return message


def explain_expected(source, exc):
    """Понятный русский текст ошибки вместо служебного шаблона."""
    expected = (exc.msg or "").removeprefix("Expected ").strip()
    found = found_text(str(exc))
    if expected == "end of text":
        return "некорректный хвост текста после последней инструкции"
    if source[exc.loc:].lstrip().startswith("(comment"):
        return "не закрыт блок-комментарий: отсутствует )"
    if "{" in expected:
        return explain_rule_expected(expected, found)
    if found:
        return f"ожидалось {expected}, найдено {found}"
    return explain_unclosed(expected)


def syntax_message(source, exc):
    """Текст ошибки синтаксиса со строкой и столбцом."""
    line, column = position_in(source, exc.loc)
    message = explain_expected(source, exc)
    return f"строка {line}, столбец {column}: {message}"


def comment_rules():
    """Правила комментариев: однострочный // и блок.

    Блок (comment ... ) закрывается скобкой, которая стоит
    на отдельной строке.
    """
    line_comment = Suppress(
        "//" + Regex(r"[^\r\n]*") + Optional(Regex(r"\r?\n"))
    )
    block_comment = Suppress(
        Regex(
            r"\(comment.*?^[ \t]*\)[ \t]*(?:\r?\n|$)",
            re.DOTALL | re.MULTILINE,
        )
    )
    return line_comment | block_comment


def make_number_action(pos):
    """Парсинг-акция: цифры → узел Number."""

    def action(_text, start, tokens):
        """Собирает узел Number из токена цифр."""
        line, column = pos(start)
        return Number(int(tokens[0]), line, column)

    return action


def make_name_ref_action(pos):
    """Парсинг-акция: имя в выражении → узел NameRef."""

    def action(_text, start, tokens):
        """Собирает узел NameRef из имени константы."""
        line, column = pos(start)
        return NameRef(tokens[0], line, column)

    return action


def make_expr_action(pos):
    """Парсинг-акция: |оп а б| → узел Expr."""

    def action(_text, start, tokens):
        """Собирает узел Expr из оператора и двух операндов."""
        line, column = pos(start)
        return Expr(tokens[1], [tokens[2], tokens[3]], line, column)

    return action


def make_dict_action(pos):
    """Парсинг-акция: пары словаря → узел DictNode."""

    def action(_text, start, tokens):
        """Собирает узел DictNode из пар ключ-значение."""
        line, column = pos(start)
        pairs = list(zip(tokens[1::2], tokens[2::2]))
        return DictNode(pairs, line, column)

    return action


def make_var_action(pos):
    """Парсинг-акция: var ИМЯ = значение; → узел VarDecl."""

    def action(_text, start, tokens):
        """Собирает узел VarDecl из объявления константы."""
        line, column = pos(start)
        return VarDecl(tokens[1], tokens[2], line, column)

    return action


def number_token(pos):
    """Токен числа с парсинг-акцией в узел Number."""
    return Word(nums).add_parse_action(make_number_action(pos))


def name_ref_token(pos):
    """Токен имени константы внутри выражения.

    Имена — только большие латинские буквы, поэтому
    ключевые слова var/max/pow не конфликтуют с ними.
    """
    return Word(UPPER_LETTERS).add_parse_action(
        make_name_ref_action(pos)
    )


def build_expr(pos):
    """Выражение в префиксной форме: |оп а б|, ровно два операнда.

    Операндом может быть число, константа или вложенное
    выражение. Выражение всегда начинается с |, поэтому
    рекурсия здесь разрешается.
    """
    expr = Forward()
    operator = (
        Keyword("max") | Keyword("pow")
        | Literal("+") | Literal("-") | Literal("*")
    )
    operand = number_token(pos) | name_ref_token(pos) | expr
    expr <<= Literal("|") + operator + operand + operand + Literal("|")
    expr.add_parse_action(make_expr_action(pos))
    return expr


def dict_value_rules(pos):
    """Возвращает тройку (значение, словарь, пара) взаимных правил.

    Значение — число, словарь или выражение (результат
    выражения — число). Словарь — пары ключ-значение;
    запятая после последней пары допустима.
    """
    value = Forward()
    dictionary = Forward()
    entry = Word(UPPER_LETTERS) + Suppress(":") + value
    dictionary <<= (
        Literal("$[")
        + Optional(
            entry
            + ZeroOrMore(Suppress(",") + entry)
            + Optional(Suppress(","))
        )
        + Literal("]")
    )
    dictionary.add_parse_action(make_dict_action(pos))
    value <<= number_token(pos) | dictionary | build_expr(pos)
    return value, dictionary, entry


def build_grammar(source):
    """Собирает грамматику pyparsing для текста программы.

    Распознаются две инструкции: объявление константы
    (var) и верхнеуровневый словарь. Комментарии
    пропускаются там, где pyparsing пропускает пробелы.
    Возвращает тройку: парсер программы, парсер одной
    инструкции и парсер пары словаря (для точных ошибок).
    """

    def pos(start):
        """Строка и столбец начала совпадения в исходном тексте."""
        return position_in(source, start)

    value, dictionary, entry = dict_value_rules(pos)
    const_decl = (
        Keyword("var") + Word(UPPER_LETTERS) + Suppress("=")
        + value + Suppress(";")
    ).add_parse_action(make_var_action(pos))
    statement = const_decl | dictionary
    program = ZeroOrMore(statement)
    program.ignore(comment_rules())
    return program, statement, entry


def parse_program(source):
    """Разбирает текст программы в список инструкций."""
    program, statement, entry = build_grammar(source)
    try:
        return list(program.parse_string(source, parse_all=True))
    except ParseException as exc:
        if "end of text" in (exc.msg or ""):
            fixed = retry_statement(source, statement, entry, exc.loc)
            if fixed is not None:
                exc = fixed
        raise TranslationError(syntax_message(source, exc)) from None


def retry_statement(source, statement, entry, loc):
    """Точная ошибка инструкции с позиции, где остановился разбор.

    ZeroOrMore останавливается на первой неудавшейся инструкции
    и не передаёт её ошибку наружу, поэтому пробуем разобрать
    инструкцию повторно — от места остановки разбора.
    """
    tail = source[loc:]
    try:
        statement.parse_string(tail)
    except ParseException as shallow:
        if shallow.msg == "Expected ']'":
            deep = entry_error(source, entry, loc + shallow.loc)
            if deep is not None:
                return deep
        return ParseException(
            source, shallow.loc + loc, shallow.msg, statement
        )
    return None


def entry_error(source, entry, key_loc):
    """Реальная ошибка внутри пары словаря, если она есть.

    При неудаче пары правило словаря «забывает» внутреннюю
    ошибку и сообщает лишь об отсутствии ]. Разбираем пару
    отдельно и получаем причину (обычно — ошибка значения).
    """
    try:
        entry.parse_string(source[key_loc:])
    except ParseException as inner:
        if inner.loc == START_POS:
            return None
        return ParseException(source, key_loc + inner.loc, inner.msg, entry)
    return None


def transform(source):
    """Переводит текст учебного языка в строку TOML."""
    program = parse_program(source)
    return render_toml(evaluate(program))


def evaluate(program):
    """Вычисляет константы и собирает модель для вывода.

    Константы используются только внутри выражений и в
    выходной файл не попадают: в файл идут пары словарей.
    """
    constants = {}
    taken = set()
    scalars = []
    tables = []
    for statement in program:
        if isinstance(statement, VarDecl):
            store_constant(statement, constants)
        else:
            append_root_entries(
                taken, statement.entries, constants, scalars, tables
            )
    return Model(scalars, tables)


def store_constant(decl, constants):
    """Вычисляет константу и кладёт её в словарь констант."""
    if decl.name in constants:
        raise TranslationError(
            f"строка {decl.line}, столбец {decl.column}: "
            f"константа {decl.name} объявлена повторно"
        )
    constants[decl.name] = to_plain(decl.value, constants)


def append_root_entries(taken, entries, constants, scalars, tables):
    """Добавляет пары верхнеуровневого словаря в модель."""
    for key, raw in entries:
        value = to_plain(raw, constants)
        if key in taken:
            raise TranslationError(
                f"строка {raw.line}, столбец {raw.column}: "
                f"имя {key} уже используется"
            )
        taken.add(key)
        if isinstance(value, int):
            scalars.append((key, value))
        else:
            tables.append((key, value))


def to_plain(node, constants):
    """Превращает узел в готовое значение: int или dict."""
    if isinstance(node, Number):
        return node.value
    if isinstance(node, DictNode):
        return build_dict(node, constants)
    return eval_expr(node, constants)


def build_dict(node, constants):
    """Собирает dict из узла словаря, проверяя ключи на повтор."""
    result = {}
    for key, value in node.entries:
        if key in result:
            raise TranslationError(
                f"строка {node.line}, столбец {node.column}: "
                f"ключ {key} повторяется в словаре"
            )
        result[key] = to_plain(value, constants)
    return result


def eval_expr(node, constants):
    """Вычисляет выражение: оператор и ровно два операнда."""
    left = eval_operand(node.operands[0], constants)
    right = eval_operand(node.operands[1], constants)
    return apply_op(node.op, left, right, node)


def eval_operand(node, constants):
    """Вычисляет операнд: число, константу или выражение."""
    if isinstance(node, Number):
        return node.value
    if isinstance(node, NameRef):
        return eval_name(node, constants)
    return eval_expr(node, constants)


def eval_name(node, constants):
    """Возвращает значение константы по имени."""
    if node.name not in constants:
        raise TranslationError(
            f"строка {node.line}, столбец {node.column}: "
            f"неизвестная константа {node.name}"
        )
    value = constants[node.name]
    if not isinstance(value, int):
        raise TranslationError(
            f"строка {node.line}, столбец {node.column}: "
            f"в выражении нужно число, а {node.name} — словарь"
        )
    return value


def apply_op(op, left, right, node):
    """Применяет оператор +, -, *, max или pow к числам."""
    if op == "+":
        return left + right
    if op == "-":
        return left - right
    if op == "*":
        return left * right
    if op == "max":
        return max(left, right)
    if right < MIN_POW_DEGREE:
        raise TranslationError(
            f"строка {node.line}, столбец {node.column}: "
            "pow: степень должна быть неотрицательной"
        )
    return left ** right


def render_toml(model):
    """Собирает строку TOML из модели."""
    lines = []
    for name, value in model.scalars:
        lines.append(f"{name} = {value}")
    for name, table in model.tables:
        emit_table(table, [name], lines)
    text = "\n".join(lines).strip("\n")
    if not text:
        return ""
    return text + "\n"


def emit_table(table, path, lines):
    """Добавляет TOML-таблицу и её вложенные таблицы в lines."""
    lines.append("")
    lines.append("[" + ".".join(path) + "]")
    for key, value in table.items():
        if isinstance(value, int):
            lines.append(f"{key} = {value}")
    for key, value in table.items():
        if isinstance(value, dict):
            emit_table(value, path + [key], lines)


def build_arg_parser():
    """Создаёт парсер аргументов командной строки."""
    parser = argparse.ArgumentParser(
        prog="conf2toml",
        description="Переводит конфигурацию учебного языка в TOML.",
    )
    parser.add_argument(
        "-i", "--in",
        dest="input",
        default=DEFAULT_INPUT,
        help=f"файл входа (по умолчанию {DEFAULT_INPUT})",
    )
    parser.add_argument(
        "-o", "--out",
        dest="output",
        default=DEFAULT_OUTPUT,
        help=f"файл выхода в формате TOML (по умолчанию {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--pause",
        action="store_true",
        help="ждать нажатие Enter перед выходом",
    )
    return parser


def read_source(path):
    """Читает текст входного файла (BOM, если есть, игнорируется)."""
    with open(path, "r", encoding="utf-8-sig") as handle:
        return handle.read()


def write_result(path, text):
    """Записывает результат в файл, создавая папки, если их нет.

    newline="\n" не даёт Windows переводить \n в \r\n, чтобы
    выходной файл был одинаковым на любой операционной системе.
    """
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def pause():
    """Ждёт нажатие Enter, чтобы окно консоли не закрывалось."""
    try:
        input("Нажмите Enter, чтобы закрыть окно...")
    except EOFError:
        pass


def main(argv=None):
    """Точка входа: читает, переводит, записывает результат."""
    args = build_arg_parser().parse_args(argv)
    try:
        source = read_source(args.input)
    except OSError:
        print(
            f"Ошибка: не удалось прочитать файл: {args.input}",
            file=sys.stderr,
        )
        return EXIT_ERROR
    try:
        result = transform(source)
    except TranslationError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return EXIT_ERROR
    try:
        write_result(args.output, result)
    except OSError:
        print(
            f"Ошибка: не удалось записать файл: {args.output}",
            file=sys.stderr,
        )
        return EXIT_ERROR
    print(f"Готово: {args.output}")
    if args.pause:
        pause()
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
