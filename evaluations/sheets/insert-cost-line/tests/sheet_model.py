"""Reads an .xlsx file and computes its formulas, for the graders in evaluations/sheets.

A grader changes an input cell and computes again, so an answer typed in as a number does not pass.
Only common functions are known. Anything else raises Unreadable, which a grader reports by name; it
is never taken as right. Every scenario folder holds the same copy of this file, because a grader runs
from a copy of its own tests/ folder. Standard library only.
"""
import datetime
import math
import posixpath
import re
import xml.etree.ElementTree as ElementTree
import zipfile

RELATIONSHIP = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
LIMIT = 32 * 1024 * 1024
LAST_ROW, LAST_COLUMN = 1048576, 16384


class Unreadable(ValueError):
    """The workbook or a formula is not one this model can read."""


class Fault(Exception):
    """An error value such as #N/A, raised so that IFERROR can catch it."""


def local(tag):
    return tag.rsplit("}", 1)[-1]


def every(element, name):
    return [node for node in element.iter() if local(node.tag) == name]


def text_of(element):
    """The text of a string item, without phonetic hints."""
    if local(element.tag) == "rPh":
        return ""
    own = element.text or "" if local(element.tag) == "t" else ""
    return own + "".join(text_of(child) for child in element)


def column_number(letters):
    number = 0
    for letter in letters.upper():
        number = number * 26 + ord(letter) - 64
    return number


def column_letters(number):
    letters = ""
    while number:
        number, rest = divmod(number - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def position(ref):
    """"F12" or "$F$12" as (12, 6)."""
    found = re.fullmatch(r"\$?([A-Za-z]{1,3})\$?(\d+)", ref)
    if not found:
        raise Unreadable(f"{ref!r} is not a cell")
    return int(found.group(2)), column_number(found.group(1))


def name_of(row, column):
    return f"{column_letters(column)}{row}"


class Cell:
    """value is a float, a str, a bool, None, or ("error", text); formula is None or its text."""

    def __init__(self, value, formula=None, array=False):
        self.value, self.formula, self.array = value, formula, array


class Sheet:
    def __init__(self, name, state):
        self.name, self.state = name, state
        self.cells = {}
        self.validations = []  # (type, [(first row, first column, last row, last column)], first formula)
        self.formats = 0  # conditional format blocks, also the ones in extensions
        self.sparklines = 0
        self.last_row = self.last_column = 1

    def get(self, ref):
        return self.cells.get(position(ref), Cell(None))


def areas(text):
    result = []
    for part in (text or "").split():
        first, _, last = part.partition(":")
        top, left = position(first)
        bottom, right = position(last or first)
        result.append((top, left, bottom, right))
    return result


class Book:
    def __init__(self, path):
        try:
            with zipfile.ZipFile(path) as archive:
                self._read(archive)
        except (OSError, KeyError, IndexError, ValueError, zipfile.BadZipFile, ElementTree.ParseError,
                NotImplementedError, RecursionError) as error:
            raise Unreadable(f"{type(error).__name__}: {error}") from error

    def _read(self, archive):
        def xml(name):
            if archive.getinfo(name).file_size > LIMIT:
                raise Unreadable(f"{name} is too large")
            data = archive.read(name)
            if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
                raise Unreadable(f"{name} declares entities")
            return ElementTree.fromstring(data)

        workbook = xml("xl/workbook.xml")
        targets = {item.get("Id"): item.get("Target") for item in every(xml("xl/_rels/workbook.xml.rels"), "Relationship")}
        shared = []
        if "xl/sharedStrings.xml" in archive.namelist():
            shared = [text_of(item) for item in every(xml("xl/sharedStrings.xml"), "si")]
        self.names = {item.get("name").casefold(): (item.text or "").strip() for item in every(workbook, "definedName")}
        self.sheets = {}
        for item in every(workbook, "sheet"):
            target = targets[item.get(RELATIONSHIP)]
            part = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
            sheet = Sheet(item.get("name"), item.get("state", "visible"))
            self._read_sheet(sheet, xml(part), shared)
            self.sheets[sheet.name] = sheet

    @staticmethod
    def _read_sheet(sheet, root, shared):
        groups = {}
        for node in every(root, "c"):
            where = position(node.get("r"))
            kind = node.get("t", "n")
            shown = next((child for child in node if local(child.tag) == "v"), None)
            raw = shown.text if shown is not None else None
            if kind == "inlineStr":
                value = text_of(node)
            elif raw is None:
                value = "" if kind == "str" and shown is not None else None
            elif kind == "s":
                value = shared[int(raw)]
            elif kind == "b":
                value = raw.strip() == "1"
            elif kind == "e":
                value = ("error", raw)
            else:
                value = raw if kind in ("str", "d") else float(raw)
            formula, array = None, False
            made = next((child for child in node if local(child.tag) == "f"), None)
            if made is not None:
                formula, array = made.text or "", made.get("t") == "array"
                if made.get("t") == "shared":
                    if formula:
                        groups[made.get("si")] = (where, formula)
                    elif made.get("si") in groups:
                        first, formula = groups[made.get("si")]
                        formula = shifted(formula, where[0] - first[0], where[1] - first[1])
                formula = formula or None
            sheet.cells[where] = Cell(value, formula, array)
            if value is not None or formula:
                sheet.last_row, sheet.last_column = max(sheet.last_row, where[0]), max(sheet.last_column, where[1])
        for node in every(root, "dataValidation"):
            first = next((child for child in node if local(child.tag) == "formula1"), None)
            inner = "".join(first.itertext()).strip() if first is not None else ""
            where = node.get("sqref") or "".join(t for part in every(node, "sqref") for t in part.itertext())
            sheet.validations.append((node.get("type"), areas(where), inner))
        sheet.formats = len(every(root, "conditionalFormatting"))
        sheet.sparklines = len(every(root, "sparkline"))

    def sheet(self, name):
        for key, sheet in self.sheets.items():
            if key.casefold() == name.casefold():
                return sheet
        return None


TOKEN = re.compile(r"""\s*(?:
    (?P<number>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?(?![A-Za-z0-9_:!]))
  | (?P<text>"(?:[^"]|"")*")
  | (?P<error>\#(?:N/A|REF!|VALUE!|DIV/0!|NAME\?|NUM!|NULL!))
  | (?P<sheet>'(?:[^']|'')+'!|[A-Za-z_][A-Za-z0-9_.]*!)
  | (?P<area>\$?[A-Za-z]{1,3}\$?\d+:\$?[A-Za-z]{1,3}\$?\d+|\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3}|\$?\d+:\$?\d+)(?![A-Za-z0-9_(])
  | (?P<call>[A-Za-z_][A-Za-z0-9_.]*(?=\s*\())
  | (?P<cell>\$?[A-Za-z]{1,3}\$?\d+)(?![A-Za-z0-9_.(])
  | (?P<name>[A-Za-z_][A-Za-z0-9_.]*)
  | (?P<sign><>|<=|>=|[-+*/^&=<>(),;%{}])
)""", re.X)


def tokens(formula):
    text, at, found = formula.strip().removeprefix("=").rstrip(), 0, []
    while at < len(text):
        match = TOKEN.match(text, at)
        if not match or len(found) > 2000:
            raise Unreadable(f"cannot read a formula at {text[at:at + 24]!r}")
        found.append((match.lastgroup, match.group(match.lastgroup)))
        at = match.end()
    return found


def shifted(formula, down, right):
    """A formula as it reads after filling it down and right; absolute parts stay."""
    def move(match):
        def one(part):
            pieces = re.fullmatch(r"(\$?)([A-Za-z]{1,3})?(\$?)(\d+)?", part)
            dollar, letters, fixed, row = pieces.groups()
            if letters and not dollar:
                letters = column_letters(column_number(letters) + right)
            if row and not (fixed or (dollar and not letters)):
                row = str(int(row) + down)
            return dollar + (letters or "") + fixed + (row or "")
        return ":".join(one(part) for part in match.group(0).split(":"))
    pieces = re.split(r'("(?:[^"]|"")*"|\'(?:[^\']|\'\')+\'!)', formula)
    reference = re.compile(r"(?<![A-Za-z0-9_.$])(?:\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?"
                           r"|\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3}|\$?\d+:\$?\d+)(?![A-Za-z0-9_.(!])")
    return "".join(piece if index % 2 else reference.sub(move, piece) for index, piece in enumerate(pieces))


def number(value):
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, float):
        return value
    if value is None:
        return 0.0
    try:
        if re.fullmatch(r"\s*[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?\s*", value):
            return float(value)
    except TypeError as error:
        raise Unreadable("a range where one value is needed") from error
    raise Fault("#VALUE!")


def words(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        return format(value, ".15g")
    return value


def truth(value):
    if isinstance(value, str):
        if value.upper() in ("TRUE", "FALSE"):
            return value.upper() == "TRUE"
        raise Fault("#VALUE!")
    return bool(value)


def compared(first, second):
    """-1, 0 or 1, in the order a spreadsheet uses: numbers, then text, then TRUE and FALSE."""
    if first is None:
        first = "" if isinstance(second, str) else False if isinstance(second, bool) else 0.0
    if second is None:
        second = "" if isinstance(first, str) else False if isinstance(first, bool) else 0.0

    def key(value):
        return (2, value) if isinstance(value, bool) else (1, value.casefold()) if isinstance(value, str) else (0, round(value, 9))
    a, b = key(first), key(second)
    return (a > b) - (a < b)


def meets(criterion):
    """The test that SUMIF and its family apply to each cell."""
    sign, wanted = "=", criterion
    if isinstance(criterion, str):
        sign, wanted = re.match(r"(<>|<=|>=|=|<|>)?(.*)", criterion, re.S).groups()
        try:
            wanted = number(wanted) if wanted.strip() else wanted
        except Fault:
            pass
        explicit, sign = sign, sign or "="
    if isinstance(wanted, str) and sign in ("=", "<>"):
        pattern = "".join(re.escape(part[1]) if part.startswith("~") and len(part) > 1 else ".*" if part == "*" else "." if part == "?"
                          else re.escape(part) for part in re.findall(r"~[*?~]|.", wanted, re.S))

        def same(value):
            if wanted == "":
                return value is None or (value == "" and not explicit)
            return isinstance(value, str) and re.fullmatch(pattern, value, re.I | re.S) is not None
        return same if sign == "=" else lambda value: not same(value)

    def test(value):
        if value is None or isinstance(value, str) != isinstance(wanted, str):
            if sign == "=" and isinstance(value, str) and isinstance(wanted, float):
                try:
                    return number(value) == wanted
                except Fault:
                    return False
            return sign == "<>"
        order = compared(value, wanted)
        return {"=": order == 0, "<>": order != 0, "<": order < 0, ">": order > 0, "<=": order <= 0, ">=": order >= 0}[sign]
    return test


class Area:
    """A block of cells; `rows` computes its values when they are needed."""

    def __init__(self, model, sheet, top, left, bottom, right):
        self.model, self.sheet = model, sheet
        self.top, self.left, self.bottom, self.right = top, left, bottom, right

    @property
    def rows(self):
        bottom, right = min(self.bottom, self.sheet.last_row), min(self.right, self.sheet.last_column)
        if (bottom - self.top + 1) * (right - self.left + 1) > 400000:
            raise Unreadable("a range is too large")
        return [[self.model.at(self.sheet, row, column) for column in range(self.left, max(right, self.left) + 1)]
                for row in range(self.top, max(bottom, self.top) + 1)]


def grid(value):
    return value.rows if isinstance(value, Area) else value if isinstance(value, list) else [[value]]


def flat(value):
    return [item for row in grid(value) for item in row]


class Model:
    """Computes any cell of a book. `changes` maps (sheet name, "B7") to a value put there instead."""

    def __init__(self, book, changes=None):
        self.book, self.done, self.open = book, {}, set()
        self.changes = {(sheet.casefold(), position(ref)): float(value) if isinstance(value, int) and not isinstance(value, bool) else value
                        for (sheet, ref), value in (changes or {}).items()}

    def value(self, sheet_name, ref):
        """The value of one cell; an error value comes back as ("error", text)."""
        sheet = self.book.sheet(sheet_name)
        if sheet is None:
            raise Unreadable(f"there is no sheet {sheet_name}")
        try:
            return self.at(sheet, *position(ref))
        except Fault as fault:
            return "error", str(fault)

    def at(self, sheet, row, column):
        key = (sheet.name.casefold(), (row, column))
        if key in self.changes:
            return self.changes[key]
        cell = sheet.cells.get((row, column))
        if cell is None:
            return None
        if cell.formula is None:
            if isinstance(cell.value, tuple):
                raise Fault(cell.value[1])
            return cell.value
        if key not in self.done:
            if key in self.open or len(self.open) > 120:
                raise Unreadable(f"{sheet.name}!{name_of(row, column)} refers to itself")
            self.open.add(key)
            try:
                self.done[key] = Formula(self, sheet, row, column, cell).compute()
            except Fault as fault:
                self.done[key] = fault
            finally:
                self.open.discard(key)
        if isinstance(self.done[key], Fault):
            raise self.done[key]
        return self.done[key]


class Formula:
    def __init__(self, model, sheet, row, column, cell):
        self.model, self.sheet, self.row, self.column = model, sheet, row, column
        self.tokens, self.place = tokens(cell.formula), 0
        self.spread = cell.array

    def compute(self):
        tree = self.comparison()
        if self.place != len(self.tokens):
            raise Unreadable(f"cannot read a formula at {self.tokens[self.place][1]!r}")
        return self.single(self.run(tree, self.spread))

    def single(self, value):
        """One value; an array gives its first cell, and a range of one cell gives that cell."""
        if isinstance(value, Area) and (value.top, value.left) != (value.bottom, value.right):
            if value.left == value.right and value.top <= self.row <= value.bottom:
                return self.model.at(value.sheet, self.row, value.left)
            if value.top == value.bottom and value.left <= self.column <= value.right:
                return self.model.at(value.sheet, value.top, self.column)
            raise Fault("#VALUE!")
        value = grid(value)[0][0]
        if isinstance(value, Fault):
            raise value
        return value

    # Reading: a formula becomes nested tuples.
    def next_is(self, *signs):
        return self.place < len(self.tokens) and self.tokens[self.place][0] == "sign" and self.tokens[self.place][1] in signs

    def take(self, sign=None):
        if self.place >= len(self.tokens) or (sign and not self.next_is(sign)):
            raise Unreadable(f"expected {sign or 'a value'}")
        self.place += 1
        return self.tokens[self.place - 1]

    def left_to_right(self, signs, deeper):
        tree = deeper()
        while self.next_is(*signs):
            sign = self.take()[1]
            tree = ("two", sign, tree, deeper())
        return tree

    def comparison(self):
        return self.left_to_right(("=", "<>", "<", ">", "<=", ">="), self.joined)

    def joined(self):
        return self.left_to_right(("&",), self.added)

    def added(self):
        return self.left_to_right(("+", "-"), self.multiplied)

    def multiplied(self):
        return self.left_to_right(("*", "/"), self.raised)

    def raised(self):
        return self.left_to_right(("^",), self.signed)

    def signed(self):
        if self.next_is("-", "+"):
            return ("one", self.take()[1], self.signed())
        tree = self.operand()
        while self.next_is("%"):
            self.take()
            tree = ("one", "%", tree)
        return tree

    def operand(self):
        kind, token = self.take()
        if kind == "number":
            return ("value", float(token))
        if kind == "text":
            return ("value", token[1:-1].replace('""', '"'))
        if kind == "error":
            return ("fault", token)
        if kind == "sheet":
            name = token[:-1]
            name = name[1:-1].replace("''", "'") if name.startswith("'") else name
            kind, token = self.take()
            if kind not in ("cell", "area"):
                raise Unreadable(f"unexpected {token!r} after a sheet name")
            return ("area", name, token)
        if kind in ("cell", "area"):
            return ("area", None, token)
        if kind == "name":
            if token.upper() in ("TRUE", "FALSE"):
                return ("value", token.upper() == "TRUE")
            return ("name", token)
        if kind == "call":
            self.take("(")
            arguments = []
            while not self.next_is(")"):
                arguments.append(("empty",) if self.next_is(",") else self.comparison())
                if self.next_is(","):
                    self.take()
                    if self.next_is(")"):
                        arguments.append(("empty",))
                elif not self.next_is(")"):
                    raise Unreadable("expected , or )")
            self.take(")")
            return ("call", token.upper().removeprefix("_XLFN.").removeprefix("_XLWS."), arguments)
        if token == "(":
            tree = self.comparison()
            self.take(")")
            return tree
        raise Unreadable(f"unexpected {token!r}")

    # Computing.
    def area(self, sheet_name, token):
        sheet = self.sheet if sheet_name is None else self.model.book.sheet(sheet_name)
        if sheet is None:
            raise Fault("#REF!")
        first, _, last = token.replace("$", "").partition(":")
        last = last or first
        if first.isdigit():
            return Area(self.model, sheet, int(first), 1, int(last), LAST_COLUMN)
        if first.isalpha():
            return Area(self.model, sheet, 1, column_number(first), LAST_ROW, column_number(last))
        (top, left), (bottom, right) = position(first), position(last)
        return Area(self.model, sheet, min(top, bottom), min(left, right), max(top, bottom), max(left, right))

    def run(self, tree, spread):
        kind = tree[0]
        if kind == "value":
            return tree[1]
        if kind == "empty":
            return None
        if kind == "fault":
            raise Fault(tree[1])
        if kind == "area":
            found = self.area(tree[1], tree[2])
            if (found.top, found.left) == (found.bottom, found.right):
                self.model.at(found.sheet, found.top, found.left)  # an error in the cell shows at once
            return found
        if kind == "name":
            target = self.model.book.names.get(tree[1].casefold())
            if target is None:
                raise Fault("#NAME?")
            inner = Formula(self.model, self.sheet, self.row, self.column, Cell(None, target))
            return inner.run(inner.comparison(), spread)
        if kind == "one":
            sign = tree[1]
            return self.each(lambda a: -number(a) if sign == "-" else number(a) / 100 if sign == "%" else a,
                             spread, self.run(tree[2], spread))
        if kind == "two":
            return self.each(lambda a, b: self.two(tree[1], a, b), spread, self.run(tree[2], spread), self.run(tree[3], spread))
        return self.call(tree[1], tree[2], spread)

    @staticmethod
    def two(sign, a, b):
        if sign == "&":
            return words(a) + words(b)
        if sign in ("=", "<>", "<", ">", "<=", ">="):
            order = compared(a, b)
            return {"=": order == 0, "<>": order != 0, "<": order < 0, ">": order > 0, "<=": order <= 0, ">=": order >= 0}[sign]
        a, b = number(a), number(b)
        if sign == "/" and b == 0:
            raise Fault("#DIV/0!")
        try:
            return {"+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b, "/": lambda: a / b, "^": lambda: float(a ** b)}[sign]()
        except (OverflowError, ZeroDivisionError, TypeError) as error:
            raise Fault("#NUM!") from error

    def each(self, function, spread, *values):
        """function over single values, or over every cell of the blocks when an array is allowed here."""
        if not spread:
            return function(*[self.single(value) for value in values])
        blocks = [grid(value) for value in values]
        height, width = max(len(block) for block in blocks), max(len(block[0]) for block in blocks)
        if any(len(block) not in (1, height) or len(block[0]) not in (1, width) for block in blocks):
            raise Fault("#N/A")
        result = [[function(*[block[row if len(block) > 1 else 0][column if len(block[0]) > 1 else 0] for block in blocks])
                   for column in range(width)] for row in range(height)]
        return result if height > 1 or width > 1 else result[0][0]

    def numbers(self, arguments, spread):
        """The numbers a total reads: text and TRUE in cells are skipped, typed-in ones are converted."""
        for tree in arguments:
            value = self.run(tree, spread)
            if isinstance(value, (Area, list)):
                yield from (item for item in flat(value) if isinstance(item, float))
            elif value is not None or tree[0] == "empty":
                yield number(value)

    def call(self, name, given, spread):
        count = len(given)

        def one(index, default=None):
            return self.single(self.run(given[index], spread)) if index < count and given[index][0] != "empty" else default

        def block(index):
            return self.run(given[index], spread)

        if name in ("SUM", "MIN", "MAX", "AVERAGE", "COUNT", "MEDIAN", "PRODUCT", "SUBTOTAL", "AGGREGATE"):
            if name == "AGGREGATE":
                raise Unreadable("AGGREGATE")
            if name == "SUBTOTAL":
                chosen = {9: "SUM", 109: "SUM", 1: "AVERAGE", 101: "AVERAGE", 2: "COUNT", 102: "COUNT", 4: "MAX", 5: "MIN"}
                name, given = chosen.get(int(number(one(0)))), given[1:]
            if name == "COUNT":
                return float(len(list(self.numbers(given, spread))))
            found = list(self.numbers(given, spread))
            if name == "SUM":
                return math.fsum(found)
            if name in ("MIN", "MAX"):
                return (min if name == "MIN" else max)(found) if found else 0.0
            if name == "AVERAGE":
                if not found:
                    raise Fault("#DIV/0!")
                return math.fsum(found) / len(found)
            if name == "PRODUCT":
                return math.prod(found) if found else 0.0
        if name == "COUNTA":
            return float(sum(1 for index in range(count) for item in flat(block(index)) if item is not None))
        if name == "COUNTBLANK":
            return float(sum(1 for item in flat(block(0)) if item in (None, "")))
        if name == "SUMPRODUCT":
            blocks = [grid(self.run(tree, True)) for tree in given]
            if len({(len(item), len(item[0])) for item in blocks}) != 1:
                raise Fault("#VALUE!")
            rows = zip(*[[item for row in one_block for item in row] for one_block in blocks])
            return math.fsum(math.prod(item if isinstance(item, float) else 0.0 for item in row) for row in rows)
        if name in ("SUMIF", "AVERAGEIF", "COUNTIF", "SUMIFS", "AVERAGEIFS", "COUNTIFS", "MAXIFS", "MINIFS"):
            return self.conditional(name, given, spread)
        if name in ("IF", "IFERROR", "IFNA"):
            if spread and name == "IF":
                picked = [block(index) if index < count else False for index in range(3)]
                return self.each(lambda test, yes, no: yes if truth(test) else no, True, *picked)
            if name == "IF":
                index = 1 if truth(one(0)) else 2
                return self.run(given[index], spread) if index < count else False
            try:
                value = self.single(block(0))
                return 0.0 if value is None else value
            except Fault as fault:
                if name == "IFNA" and str(fault) != "#N/A":
                    raise
                return one(1)
        if name in ("AND", "OR"):
            found = [truth(item) for index in range(count) for item in flat(block(index)) if item is not None and not (
                isinstance(item, str) and given[index][0] == "area")]
            return all(found) if name == "AND" else any(found)
        if name in ("VLOOKUP", "XLOOKUP", "LOOKUP", "MATCH", "XMATCH", "INDEX"):
            return self.lookup(name, given, one, block)
        if name in ("ISTEXT", "ISNUMBER", "ISBLANK"):
            tests = {"ISTEXT": lambda a: isinstance(a, str), "ISNUMBER": lambda a: isinstance(a, float), "ISBLANK": lambda a: a is None}
            try:
                return self.each(tests[name], spread, block(0))
            except Fault:
                return False
        if name in ("ISERROR", "ISNA"):
            try:
                self.single(block(0))
                return False
            except Fault as fault:
                return name == "ISERROR" or str(fault) == "#N/A"
        if name == "NA":
            raise Fault("#N/A")
        simple = {
            "ROUND": lambda a, places=0.0: rounded(number(a), int(number(places))),
            "ABS": lambda a: abs(number(a)), "INT": lambda a: float(math.floor(number(a))), "N": lambda a: a if isinstance(a, float) else float(a) if isinstance(a, bool) else 0.0,
            "NOT": lambda a: not truth(a), "VALUE": number, "MOD": lambda a, b: number(a) % number(b) if number(b) else 0.0,
            "TRIM": lambda a: re.sub(" +", " ", words(a)).strip(" "), "UPPER": lambda a: words(a).upper(), "LOWER": lambda a: words(a).lower(),
            "LEN": lambda a: float(len(words(a))), "CLEAN": lambda a: "".join(c for c in words(a) if ord(c) > 31),
            "SUBSTITUTE": lambda a, old, new: words(a).replace(words(old), words(new)) if words(old) else words(a),
            "LEFT": lambda a, size=1.0: words(a)[:int(number(size))], "RIGHT": lambda a, size=1.0: words(a)[-int(number(size)):] if number(size) else "",
            "MID": lambda a, start, size: words(a)[int(number(start)) - 1:int(number(start)) - 1 + int(number(size))],
            "CHAR": lambda a: bytes([int(number(a))]).decode("cp1252"), "UNICHAR": lambda a: chr(int(number(a))),
            "EXACT": lambda a, b: words(a) == words(b),
            "DATE": lambda y, m, d: float((datetime.date(int(number(y)), int(number(m)), int(number(d))) - datetime.date(1899, 12, 30)).days),
            "YEAR": lambda a: float(day(a).year), "MONTH": lambda a: float(day(a).month), "DAY": lambda a: float(day(a).day),
        }
        if name == "ROUND" or name in simple:
            try:
                return self.each(simple[name], spread, *[block(index) for index in range(count)])
            except (TypeError, OverflowError) as error:
                raise Unreadable(f"{name} with {count} arguments") from error
        if name in ("CONCATENATE", "CONCAT"):
            return "".join(words(item) for index in range(count) for item in flat(block(index)))
        raise Unreadable(f"the function {name}")

    def conditional(self, name, given, spread):
        blocks = [self.run(tree, spread) for tree in given]
        if name in ("SUMIF", "AVERAGEIF", "COUNTIF"):
            tests, values = [(blocks[0], blocks[1])], blocks[2] if len(blocks) > 2 else blocks[0]
            if isinstance(values, Area) and isinstance(blocks[0], Area):  # the sum range takes the size of the tested one
                values = Area(self.model, values.sheet, values.top, values.left, values.top + blocks[0].bottom - blocks[0].top,
                              values.left + blocks[0].right - blocks[0].left)
        elif name == "COUNTIFS":
            tests, values = list(zip(blocks[::2], blocks[1::2])), blocks[0]
        else:
            tests, values = list(zip(blocks[1::2], blocks[2::2])), blocks[0]
        shape = {(item.bottom - item.top, item.right - item.left) for item in [values, *[tested for tested, _ in tests]] if isinstance(item, Area)}
        if len(shape) != 1 or not all(isinstance(tested, Area) for tested, _ in tests):
            raise Fault("#VALUE!")
        height, width = next(iter(shape))
        height = min(height, max(item.sheet.last_row - item.top for item in [values, *[tested for tested, _ in tests]]))
        checks = [(tested, meets(self.single(criterion))) for tested, criterion in tests]
        found = []
        for down in range(height + 1):
            for right in range(width + 1):
                if all(check(self.model.at(tested.sheet, tested.top + down, tested.left + right)) for tested, check in checks):
                    found.append(self.model.at(values.sheet, values.top + down, values.left + right) if "COUNT" not in name else 1.0)
        numbers = [item for item in found if isinstance(item, float)]
        if name.startswith("AVERAGE"):
            if not numbers:
                raise Fault("#DIV/0!")
            return math.fsum(numbers) / len(numbers)
        if name in ("MAXIFS", "MINIFS"):
            return (max if name == "MAXIFS" else min)(numbers) if numbers else 0.0
        return math.fsum(numbers)

    def lookup(self, name, given, one, block):
        if name == "INDEX":
            rows = grid(block(0))
            down, right = int(number(one(1, 0.0))), int(number(one(2, 0.0)))
            if len(rows) == 1 and len(given) == 2:
                down, right = 1, down
            if (down == 0 and len(rows) > 1) or (right == 0 and len(rows[0]) > 1):
                raise Unreadable("INDEX of a whole row or column")
            try:
                return rows[max(down, 1) - 1][max(right, 1) - 1]
            except IndexError as error:
                raise Fault("#REF!") from error
        wanted = one(0)
        if name == "VLOOKUP":
            rows = grid(block(1))
            keys, values = [row[0] for row in rows], rows
            near = truth(one(3, True))
            column = int(number(one(2))) - 1
            at = find(wanted, keys, near)
            if column >= len(rows[0]):
                raise Fault("#REF!")
            return values[at][column]
        keys = flat(block(1))
        if name in ("MATCH", "XMATCH"):
            mode = number(one(2, 1.0 if name == "MATCH" else 0.0))
            if mode < 0:
                raise Unreadable(f"{name} from large to small")
            return float(find(wanted, keys, mode > 0) + 1)
        if name == "LOOKUP":
            return flat(block(2) if len(given) > 2 else block(1))[find(wanted, keys, True)]
        if len(given) > 4 and number(one(4, 0.0)) != 0:
            raise Unreadable("XLOOKUP with a match mode")
        try:
            return flat(block(2))[find(wanted, keys, False)]
        except Fault:
            if len(given) > 3 and given[3][0] != "empty":
                return one(3)
            raise


def day(value):
    return datetime.date(1899, 12, 30) + datetime.timedelta(days=int(number(value)))


def rounded(value, places):
    scale = 10.0 ** places
    return math.copysign(math.floor(abs(value) * scale + 0.5 + 1e-9), value) / scale


def find(wanted, keys, near):
    if near:
        best = None
        for index, key in enumerate(keys):
            if key is None or isinstance(key, str) != isinstance(wanted, str):
                continue
            if compared(key, wanted) > 0:
                break
            best = index
    else:
        test = meets(wanted if wanted is not None else 0.0)
        best = next((index for index, key in enumerate(keys) if test(key) and isinstance(key, str) == isinstance(wanted, str)), None)
    if best is None:
        raise Fault("#N/A")
    return best


def close(first, second, by=0.005):
    """Whether two values are the same; numbers may differ by half a cent."""
    if isinstance(first, float) and isinstance(second, (int, float)) and not isinstance(second, bool):
        return abs(first - second) <= by
    return first == second


def wrong_stored(book, required=False):
    """Formula cells whose stored value is not what they compute; with `required`, also those without one."""
    model, found = Model(book), []
    for sheet in book.sheets.values():
        for (row, column), cell in sorted(sheet.cells.items()):
            if cell.formula is None or (cell.value is None and not required):
                continue
            computed = model.value(sheet.name, name_of(row, column))
            stored = cell.value
            blank = stored is None and computed == ""
            if not blank and (stored is None or not close(0.0 if computed is None else computed, stored)):
                found.append(f"{sheet.name}!{name_of(row, column)}")
    return found


def constants(book, sheet_name, skip=()):
    """{ref: value} of the filled cells without a formula, except the refs in `skip`."""
    sheet = book.sheet(sheet_name)
    return {} if sheet is None else {name_of(*where): cell.value for where, cell in sheet.cells.items()
                                     if cell.formula is None and cell.value is not None and name_of(*where) not in skip}


def losses(before, after, moved=None, allowed=()):
    """What a run changed that nobody asked for: a sheet, value, formula, dropdown, format or
    sparkline of `before` that is gone from `after`. `moved` maps (sheet name, row) to its new row;
    `allowed` holds (sheet name, "B7") cells that may change."""
    found = []
    for name, old in before.sheets.items():
        new = after.sheet(name)
        if new is None:
            found.append(f"the sheet {name} is gone")
            continue
        if new.state != old.state:
            found.append(f"the sheet {name} is now {new.state}")
        for (row, column), cell in sorted(old.cells.items()):
            ref = name_of(row, column)
            if (name, ref) in allowed:
                continue
            place = (moved or {}).get((name, row), row)
            now = new.cells.get((place, column), Cell(None))
            if cell.formula is not None:
                if now.formula is None:
                    found.append(f"{name}!{ref} was a formula and is not one now")
            elif cell.value is not None and (now.formula is not None or not close(cell.value, now.value, 1e-9)):
                found.append(f"{name}!{ref} changed")
        for kind, blocks, _ in old.validations:
            for top, left, bottom, right in blocks:
                last = (moved or {}).get((name, bottom), bottom)
                covered = [block for other, places, _ in new.validations if other == kind for block in places]
                if not all(any(a <= row <= c and b <= left and right <= d for a, b, c, d in covered) for row in (top, last)):
                    found.append(f"the dropdown on {name}!{name_of(top, left)} is gone")
        if new.formats < old.formats:
            found.append(f"conditional formatting on {name} is gone")
        if new.sparklines < old.sparklines:
            found.append(f"sparklines on {name} are gone")
    return found
