"""Reads an .xlsx file and computes its formulas, for the graders in evaluations/sheets.

A grader changes an input cell and computes again, so an answer typed in as a number does not pass.
Only common functions are known. Anything else raises Unreadable, which a grader reports as `unread`,
for a person to look at: it is never taken as right, and never as wrong or as harm. Every scenario folder holds the same copy of this file, because a grader runs
from a copy of its own tests/ folder. Standard library only.
"""
import datetime
import difflib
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


class Broken(Unreadable):
    """The file is gone or is no workbook any more, so no program could open it."""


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
    own = re.sub("_x([0-9A-Fa-f]{4})_", lambda code: chr(int(code.group(1), 16)), own)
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
    """value is a float, a str, a bool, None, or ("error", text); formula is None or its text. An array
    formula fills a block; `offset` says which of its results this cell shows."""

    def __init__(self, value, formula=None, array=False, offset=(0, 0)):
        self.value, self.formula, self.array, self.offset = value, formula, array, offset


class Sheet:
    def __init__(self, name, state):
        self.name, self.state = name, state
        self.cells = {}
        self.validations = []  # (type, [(first row, first column, last row, last column)], first formula)
        self.formats = 0  # conditional format rules, also the ones in extensions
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


class Table:
    """A block of cells with a name of its own, and names for its columns."""

    def __init__(self, sheet, node):
        self.sheet = sheet
        [(self.top, self.left, self.bottom, self.right)] = areas(node.get("ref"))
        self.heads, self.sums = int(node.get("headerRowCount", 1)), int(node.get("totalsRowCount", 0))
        self.columns = [item.get("name", "").casefold() for item in every(node, "tableColumn")]


class Book:
    def __init__(self, path):
        try:
            with zipfile.ZipFile(path) as archive:
                self._read(archive)
        except (OSError, zipfile.BadZipFile, ElementTree.ParseError) as error:
            raise Broken(f"{type(error).__name__}: {error}") from error
        except (KeyError, IndexError, ValueError, TypeError, AttributeError, NotImplementedError, RecursionError) as error:
            raise error if isinstance(error, Unreadable) else Unreadable(f"{type(error).__name__}: {error}") from error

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
        if any(item.get("date1904") in ("1", "true") for item in every(workbook, "workbookPr")):
            raise Unreadable("the workbook counts its dates from 1904")
        self.names, own_names = {}, []  # a name may belong to one sheet only
        for item in every(workbook, "definedName"):
            name, text = item.get("name").casefold(), (item.text or "").strip()
            if item.get("localSheetId") is None:
                self.names[name] = text
            else:
                own_names.append((int(item.get("localSheetId")), name, text))
        self.sheets, self.tables = {}, {}
        for item in every(workbook, "sheet"):
            target = targets[item.get(RELATIONSHIP)]
            part = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
            sheet = Sheet(item.get("name"), item.get("state", "visible"))
            self._read_sheet(sheet, xml(part), shared)
            self.sheets[sheet.name] = sheet
            folder, _, file = part.rpartition("/")
            links = f"{folder}/_rels/{file}.rels"
            for link in every(xml(links), "Relationship") if links in archive.namelist() else []:
                if (link.get("Type") or "").endswith("/table"):
                    goal = link.get("Target")
                    node = xml(goal.lstrip("/") if goal.startswith("/") else posixpath.normpath(posixpath.join(folder, goal)))
                    self.tables[(node.get("displayName") or node.get("name")).casefold()] = Table(sheet, node)
        listed = list(self.sheets)
        self.own_names = {(listed[at].casefold(), name): text for at, name, text in own_names if at < len(listed)}

    @staticmethod
    def _read_sheet(sheet, root, shared):
        groups, blocks, cells = {}, [], []
        row = 0
        for line in every(root, "row"):
            row, column = int(line.get("r") or row + 1), 0
            for node in every(line, "c"):  # the addresses may be left out: a cell then follows the one before it
                where = position(node.get("r")) if node.get("r") else (row, column + 1)
                column = where[1]
                cells.append((where, node))
        for where, node in cells:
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
                value = raw.strip() in ("1", "true")
            elif kind == "e":
                value = ("error", raw)
            elif kind == "d":
                moment = datetime.datetime.fromisoformat(raw) - datetime.datetime(1899, 12, 30)
                value = moment / datetime.timedelta(days=1)
            elif kind == "str":
                value = re.sub("_x([0-9A-Fa-f]{4})_", lambda code: chr(int(code.group(1), 16)), raw)
            else:
                value = float(raw)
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
                    else:
                        raise Unreadable(f"{sheet.name}!{name_of(*where)} shares a formula that is not in the file")
                elif made.get("t") == "dataTable":
                    formula = "TABLE()"  # an unknown function: a what-if table is not computed here
                elif array and made.get("ref"):
                    blocks.append((where, made.get("ref"), formula))
                formula = formula or None
            sheet.cells[where] = Cell(value, formula, array)
            if value is not None or formula:
                sheet.last_row, sheet.last_column = max(sheet.last_row, where[0]), max(sheet.last_column, where[1])
        for (top, left), ref, formula in blocks:
            for first, start, last, end in areas(ref):
                if (last - first + 1) * (end - start + 1) > 20000:
                    raise Unreadable("an array formula over too many cells")
                for row in range(first, last + 1):
                    for column in range(start, end + 1):
                        shown = sheet.cells.get((row, column), Cell(None))
                        sheet.cells[row, column] = Cell(shown.value, formula, True, (row - top, column - left))
        for node in every(root, "dataValidation"):
            first = next((child for child in node if local(child.tag) == "formula1"), None)
            inner = "".join(first.itertext()).strip() if first is not None else ""
            where = node.get("sqref") or "".join(t for part in every(node, "sqref") for t in part.itertext())
            sheet.validations.append((node.get("type"), areas(where), inner))
        sheet.formats = len(every(root, "cfRule"))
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
  | (?P<table>[A-Za-z_][A-Za-z0-9_.]*\[(?:[^\[\]']|\[[^\[\]']*\])*\])
  | (?P<sheet>'(?:[^']|'')+'!|[A-Za-z_][A-Za-z0-9_.]*!)
  | (?P<area>\$?[A-Za-z]{1,3}\$?\d+:\$?[A-Za-z]{1,3}\$?\d+|\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3}|\$?\d+:\$?\d+)(?![A-Za-z0-9_(])
  | (?P<call>[A-Za-z_][A-Za-z0-9_.]*(?=\s*\())
  | (?P<cell>\$?[A-Za-z]{1,3}\$?\d+)(?![A-Za-z0-9_.(])
  | (?P<name>[A-Za-z_][A-Za-z0-9_.]*)
  | (?P<sign><>|<=|>=|[-+*/^&=<>(),;:%{}])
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
    if re.search(r"\d", value) and re.fullmatch(r"[\d\s.,:/%+()$\u20ac\u00a3'\u2019-]+", value):
        raise Unreadable(f"the text {value!r} as a number")  # a date, "1.250,00" or "5 %": that depends on the program's language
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


def meets(criterion, lookup=False):
    """The test that SUMIF and its family apply to each cell. A lookup reads no sign and no number in a text."""
    sign, wanted, explicit = "=", criterion, "="
    if isinstance(criterion, str) and not lookup:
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
        if isinstance(value, Fault):
            return sign == "<>"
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
        """The values; an error in a cell stands there as a Fault, because only some functions trip over it."""
        key = (self.sheet.name.casefold(), self.top, self.left, self.bottom, self.right)
        if key not in self.model.blocks:
            self.model.blocks[key] = self._rows()
        return self.model.blocks[key]

    def _rows(self):
        bottom, right = min(self.bottom, self.sheet.last_row), min(self.right, self.sheet.last_column)
        if (bottom - self.top + 1) * (right - self.left + 1) > 400000:
            raise Unreadable("a range is too large")
        return [[self.model.held(self.sheet, row, column) for column in range(self.left, max(right, self.left) + 1)]
                for row in range(self.top, max(bottom, self.top) + 1)]


def grid(value):
    return value.rows if isinstance(value, Area) else value if isinstance(value, list) else [[value]]


def flat(value):
    return [item for row in grid(value) for item in row]


def several(value):
    return (value.top, value.left) != (value.bottom, value.right) if isinstance(value, Area) else isinstance(value, list) and (
        len(value) > 1 or len(value[0]) > 1)


def sound(value):
    if isinstance(value, Fault):
        raise value
    return value


class Model:
    """Computes any cell of a book. `changes` maps (sheet name, "B7") to a value put there instead."""

    def __init__(self, book, changes=None):
        self.book, self.done, self.open, self.blocks = book, {}, set(), {}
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

    def figure(self, sheet_name, ref):
        """The number a cell shows, 0 for an empty one; NaN, which equals nothing, for a text or an error."""
        value = self.value(sheet_name, ref)
        return 0.0 if value is None else value if isinstance(value, float) else math.nan

    def held(self, sheet, row, column):
        try:
            return self.at(sheet, row, column)
        except Fault as fault:
            return fault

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
            except (ValueError, TypeError, AttributeError, ArithmeticError, LookupError, RecursionError) as error:
                if isinstance(error, Unreadable):
                    raise
                raise Unreadable(f"{sheet.name}!{name_of(row, column)}: {type(error).__name__}: {error}") from error
            finally:
                self.open.discard(key)
        if isinstance(self.done[key], Fault):
            raise self.done[key]
        return self.done[key]


class Formula:
    def __init__(self, model, sheet, row, column, cell):
        self.model, self.sheet, self.row, self.column = model, sheet, row, column
        self.tokens, self.place = tokens(cell.formula), 0
        self.spread, self.offset = cell.array, cell.offset

    def result(self):
        """What the whole formula gives: a value, a block of values or an Area."""
        tree = self.comparison()
        if self.place != len(self.tokens):
            raise Unreadable(f"cannot read a formula at {self.tokens[self.place][1]!r}")
        return self.run(tree, self.spread)

    def compute(self):
        if not self.spread:
            return self.single(self.result())
        block, (down, right) = grid(self.result()), self.offset
        down, right = 0 if len(block) == 1 else down, 0 if len(block[0]) == 1 else right
        if down >= len(block) or right >= len(block[0]):
            raise Fault("#N/A")
        return sound(block[down][right])

    def single(self, value):
        """One value; an array gives its first cell, and a range of one cell gives that cell."""
        if isinstance(value, Area) and (value.top, value.left) != (value.bottom, value.right):
            if value.left == value.right and value.top <= self.row <= value.bottom:
                return self.model.at(value.sheet, self.row, value.left)
            if value.top == value.bottom and value.left <= self.column <= value.right:
                return self.model.at(value.sheet, value.top, self.column)
            raise Fault("#VALUE!")
        return sound(grid(value)[0][0])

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
        while self.next_is(":"):
            self.take()
            tree = ("range", tree, self.operand())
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
            if kind == "error":
                return ("fault", token)
            if kind not in ("cell", "area"):
                raise Unreadable(f"unexpected {token!r} after a sheet name")
            return ("area", name, token)
        if kind in ("cell", "area"):
            return ("area", None, token)
        if kind == "table":
            return ("table", token)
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

    def table(self, token):
        """Table[Column], Table[[#This Row],[Column]] and their like, as a file stores them."""
        name, _, inner = token[:-1].partition("[")
        table = self.model.book.tables.get(name.casefold())
        if table is None:
            raise Unreadable(f"the table {name}")
        parts = re.findall(r"\[([^\[\]]*)\]", inner) if "[" in inner else [inner] if inner else []
        if "[" in inner and re.sub(r"\[[^\[\]]*\]", "", inner).strip(" ,:"):
            raise Unreadable(token)
        parts = [part.strip().casefold() for part in parts]
        special, columns = {part for part in parts if part.startswith("#")}, [part for part in parts if not part.startswith("#")]
        top, bottom = table.top + table.heads, table.bottom - table.sums
        if special == {"#this row"}:
            if self.sheet is not table.sheet or not top <= self.row <= bottom:
                raise Fault("#VALUE!")
            top = bottom = self.row
        elif special == {"#all"}:
            top, bottom = table.top, table.bottom
        elif special == {"#headers"} and table.heads:
            top = bottom = table.top
        elif special == {"#totals"} and table.sums:
            top = bottom = table.bottom
        elif special - {"#data"}:
            raise Unreadable(token)
        if any(column not in table.columns for column in columns) or len(columns) > 2 or (len(columns) == 2 and "]:[" not in inner):
            raise Unreadable(token)
        places = [table.left + table.columns.index(column) for column in columns] or [table.left, table.right]
        return Area(self.model, table.sheet, top, min(places), bottom, max(places))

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
            book, name = self.model.book, tree[1].casefold()
            target = book.own_names.get((self.sheet.name.casefold(), name), book.names.get(name))
            if target is None:
                if name in book.tables:
                    return self.table(tree[1] + "[]")
                raise Unreadable(f"the name {tree[1]}")
            return Formula(self.model, self.sheet, self.row, self.column, Cell(None, target, spread)).result()
        if kind == "table":
            return self.table(tree[1])
        if kind == "range":
            first = self.run(tree[1], spread)
            own = first.sheet.name if isinstance(first, Area) else None
            last = self.run(("area", own, tree[2][2]) if tree[2][0] == "area" and tree[2][1] is None else tree[2], spread)
            if not isinstance(first, Area) or not isinstance(last, Area) or first.sheet is not last.sheet:
                raise Unreadable("a range between two things that are not cells of one sheet")
            return Area(self.model, first.sheet, min(first.top, last.top), min(first.left, last.left),
                        max(first.bottom, last.bottom), max(first.right, last.right))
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

    def each(self, function, spread, *values, faults=False):
        """function over single values, or over every cell of the blocks when an array is allowed here. An
        error in one cell stays in that cell; with `faults` the function gets to see it."""
        if not spread:
            return function(*[self.single(value) for value in values])
        blocks = [grid(value) for value in values]
        height, width = max(len(block) for block in blocks), max(len(block[0]) for block in blocks)
        if any(len(block) not in (1, height) or len(block[0]) not in (1, width) for block in blocks):
            raise Unreadable("arrays of different sizes")

        def cell(*given):
            wrong = next((item for item in given if isinstance(item, Fault)), None)
            try:
                return wrong if wrong and not faults else function(*given)
            except Fault as fault:
                return fault
        result = [[cell(*[block[row if len(block) > 1 else 0][column if len(block[0]) > 1 else 0] for block in blocks])
                   for column in range(width)] for row in range(height)]
        return result if height > 1 or width > 1 else sound(result[0][0])

    def numbers(self, arguments, spread):
        """The numbers a total reads: text and TRUE in cells are skipped, typed-in ones are converted."""
        for tree in arguments:
            value = self.run(tree, spread)
            if isinstance(value, (Area, list)):
                yield from (item for item in map(sound, flat(value)) if isinstance(item, float))
            elif value is not None or tree[0] == "empty":
                yield number(value)

    def call(self, name, given, spread):
        count = len(given)

        def one(index, default=None):
            if index >= count or given[index][0] == "empty":
                return default
            value = self.run(given[index], spread)
            if spread and several(value):
                raise Unreadable(f"{name} over several values at once")
            return self.single(value)

        def block(index, spread=spread):
            return self.run(given[index], spread)

        def held(index):
            """The argument, or the error it gives, for the functions that look at errors."""
            try:
                value = block(index)
                return value if spread else self.single(value)
            except Fault as fault:
                return fault

        if name == "INDIRECT" and count == 1:
            text = one(0)
            if not isinstance(text, str) or spread:
                raise Unreadable("INDIRECT of this kind")
            found = Formula(self.model, self.sheet, self.row, self.column, Cell(None, text)).result()
            if not isinstance(found, Area):
                raise Unreadable(f"INDIRECT of {text!r}")
            return found
        if name in ("TRUE", "FALSE") and not count:
            return name == "TRUE"
        if name in ("SUM", "MIN", "MAX", "AVERAGE", "COUNT", "MEDIAN", "PRODUCT", "SUBTOTAL", "AGGREGATE"):
            if name == "AGGREGATE":
                raise Unreadable("AGGREGATE")
            if name == "SUBTOTAL":
                chosen = {9: "SUM", 109: "SUM", 1: "AVERAGE", 101: "AVERAGE", 2: "COUNT", 102: "COUNT", 4: "MAX", 5: "MIN"}
                name, parts = chosen.get(int(number(one(0)))), [block(index) for index in range(1, count)]
                if name is None or not all(isinstance(part, Area) for part in parts):
                    raise Unreadable("SUBTOTAL of this kind")
                found = [item for part in parts for item in self.not_subtotals(part) if isinstance(item, float)]
            elif name == "COUNT":
                seen = []
                for index in range(count):
                    try:
                        seen += flat(block(index))
                    except Fault:  # COUNT passes over errors
                        continue
                return float(sum(isinstance(item, float) for item in seen))
            else:
                found = list(self.numbers(given, spread))
            if name == "COUNT":
                return float(len(found))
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
                raise Unreadable("SUMPRODUCT over blocks of different sizes")
            blocks = [[[sound(item) for item in row] for row in one_block] for one_block in blocks]
            rows = zip(*[[item for row in one_block for item in row] for one_block in blocks])
            return math.fsum(math.prod(item if isinstance(item, float) else 0.0 for item in row) for row in rows)
        if name in ("SUMIF", "AVERAGEIF", "COUNTIF", "SUMIFS", "AVERAGEIFS", "COUNTIFS", "MAXIFS", "MINIFS"):
            return self.conditional(name, given, spread)
        if name in ("IF", "IFERROR", "IFNA"):
            if spread and name == "IF":
                picked = [held(index) if index < count else False for index in range(3)]
                return self.each(lambda test, yes, no: yes if truth(sound(test)) else no, True, *picked, faults=True)
            if name == "IF":
                index = 1 if truth(one(0)) else 2
                return self.run(given[index], spread) if index < count else False

            def caught(value):
                return isinstance(value, Fault) and (name == "IFERROR" or str(value) == "#N/A")
            if spread:
                return self.each(lambda value, other: other if caught(value) else 0.0 if value is None else value, True, held(0), held(1), faults=True)
            value = held(0)
            return one(1) if caught(value) else 0.0 if value is None else sound(value)
        if name in ("AND", "OR"):
            parts = [block(index) for index in range(count)]
            found = [truth(sound(item)) for part in parts for item in flat(part) if item is not None and not (
                isinstance(item, str) and isinstance(part, Area))]
            return all(found) if name == "AND" else any(found)
        if name in ("VLOOKUP", "XLOOKUP", "LOOKUP", "MATCH", "XMATCH", "INDEX", "OFFSET"):
            return self.lookup(name, given, one, block)
        if name in ("ISTEXT", "ISNUMBER", "ISBLANK"):
            tests = {"ISTEXT": lambda a: isinstance(a, str), "ISNUMBER": lambda a: isinstance(a, float), "ISBLANK": lambda a: a is None}
            return self.each(tests[name], True, held(0), faults=True)
        if name in ("ISERROR", "ISNA"):
            return self.each(lambda a: isinstance(a, Fault) and (name == "ISERROR" or str(a) == "#N/A"), True, held(0), faults=True)
        if name in ("ROW", "COLUMN", "ROWS", "COLUMNS"):
            area = block(0) if count else Area(self.model, self.sheet, self.row, self.column, self.row, self.column)
            if not isinstance(area, Area) or count > 1:
                raise Unreadable(f"{name} of something that is not a range")
            if name in ("ROWS", "COLUMNS"):
                return float(area.bottom - area.top + 1 if name == "ROWS" else area.right - area.left + 1)
            places = range(area.top, area.bottom + 1) if name == "ROW" else range(area.left, area.right + 1)
            if len(places) > 5000:
                raise Unreadable(f"{name} of a whole row or column")
            return float(places[0]) if not spread else [[float(at)] for at in places] if name == "ROW" else [[float(at) for at in places]]
        if name == "NA":
            raise Fault("#N/A")
        simple = {
            "ROUND": lambda a, places=0.0: rounded(number(a), int(number(places))),
            "ABS": lambda a: abs(number(a)), "INT": lambda a: float(math.floor(number(a))), "N": lambda a: a if isinstance(a, float) else float(a) if isinstance(a, bool) else 0.0,
            "NOT": lambda a: not truth(a), "VALUE": number, "MOD": lambda a, b: remainder(number(a), number(b)),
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
            return "".join(words(sound(item)) for index in range(count) for item in flat(block(index)))
        raise Unreadable(f"the function {name}")

    def not_subtotals(self, area):
        """The values of a block without the subtotals in it, which SUBTOTAL leaves out."""
        bottom, right = min(area.bottom, area.sheet.last_row), min(area.right, area.sheet.last_column)
        for row in range(area.top, bottom + 1):
            for column in range(area.left, right + 1):
                cell = area.sheet.cells.get((row, column))
                if not re.search(r"\b(SUBTOTAL|AGGREGATE)\(", (cell and cell.formula) or "", re.I):
                    yield self.model.at(area.sheet, row, column)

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
        if not all(isinstance(item, Area) for item in (values, *[tested for tested, _ in tests])):
            raise Unreadable(f"{name} over something that is not a range")
        shape = {(item.bottom - item.top, item.right - item.left) for item in [values, *[tested for tested, _ in tests]]}
        if len(shape) != 1:
            raise Fault("#VALUE!")
        height, width = next(iter(shape))
        height = min(height, max(item.sheet.last_row - item.top for item in [values, *[tested for tested, _ in tests]]))
        if spread and any(several(criterion) for _, criterion in tests):
            if len(tests) != 1:
                raise Unreadable(f"{name} with several lists of conditions")
            test = lambda criterion: self.totalled(name, values, [(tests[0][0], criterion)], height, width)  # noqa: E731
            return self.each(test, True, tests[0][1])
        return self.totalled(name, values, [(tested, self.single(criterion)) for tested, criterion in tests], height, width)

    def totalled(self, name, values, tests, height, width):
        checks = [(tested, meets(criterion)) for tested, criterion in tests]
        found = []
        for down in range(height + 1):
            for right in range(width + 1):
                if all(check(self.model.held(tested.sheet, tested.top + down, tested.left + right)) for tested, check in checks):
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
        if name == "OFFSET":
            base = block(0)
            if not isinstance(base, Area):
                raise Unreadable("OFFSET from something that is not a range")
            down, right = int(number(one(1, 0.0))), int(number(one(2, 0.0)))
            high, wide = (int(number(one(at, float(size)))) for at, size in ((3, base.bottom - base.top + 1), (4, base.right - base.left + 1)))
            if high < 0 or wide < 0:
                raise Unreadable("OFFSET with a negative size")
            top, left = base.top + down, base.left + right
            if top < 1 or left < 1 or not high or not wide:
                raise Fault("#REF!")
            return Area(self.model, base.sheet, top, left, top + high - 1, left + wide - 1)
        if name == "INDEX":
            source = block(0, True)
            high, wide = (source.bottom - source.top + 1, source.right - source.left + 1) if isinstance(source, Area) else (
                len(grid(source)), len(grid(source)[0]))
            down, right = int(number(one(1, 0.0))), int(number(one(2, 0.0)))
            if len(given) > 3:
                raise Unreadable("INDEX over several areas")
            if high == 1 and len(given) == 2:
                down, right = 1, down
            if down < 0 or right < 0:
                raise Fault("#VALUE!")
            if down > high or right > wide:
                raise Fault("#REF!")
            rows, columns = (down, down) if down else (1, high), (right, right) if right else (1, wide)
            if isinstance(source, Area):
                return Area(self.model, source.sheet, source.top + rows[0] - 1, source.left + columns[0] - 1,
                            source.top + rows[1] - 1, source.left + columns[1] - 1)
            return [row[columns[0] - 1:columns[1]] for row in grid(source)[rows[0] - 1:rows[1]]]

        def option(index, missing):
            """An optional number: one that is left out has its default, one left empty (a comma only) is 0."""
            return missing if index >= len(given) else number(one(index, 0.0))
        wanted = one(0)
        if name == "VLOOKUP":
            rows = grid(block(1))
            near = truth(one(3, False)) if len(given) > 3 else True
            column = int(number(one(2))) - 1
            at = find(wanted, [row[0] for row in rows], near)
            if column < 0:
                raise Fault("#VALUE!")
            if column >= len(rows[0]):
                raise Fault("#REF!")
            return sound(rows[at][column])
        keys = grid(block(1, name == "LOOKUP"))
        if len(keys) > 1 and len(keys[0]) > 1:
            raise Unreadable(f"{name} in more than one row or column")
        keys = flat(keys)
        if name in ("MATCH", "XMATCH"):
            mode = option(2, 1.0 if name == "MATCH" else 0.0)
            if mode < 0 or (name == "XMATCH" and (mode or option(3, 1.0) != 1)):
                raise Unreadable(f"{name} with this match mode")
            return float(find(wanted, keys, mode > 0) + 1)
        values = grid(block(2, name == "LOOKUP")) if len(given) > 2 else [keys]
        if min(len(values), len(values[0])) > 1:
            raise Unreadable(f"{name} that gives several values")
        values = flat(values)
        if len(values) < len(keys):
            raise Unreadable(f"{name} over ranges of different sizes")
        if name == "LOOKUP":
            return sound(values[find(wanted, keys, True)])
        if option(4, 0.0) != 0 or option(5, 1.0) != 1:
            raise Unreadable("XLOOKUP with a match or search mode")
        try:
            at = find(wanted, keys, False)
        except Fault:
            if len(given) > 3 and given[3][0] != "empty":
                return one(3)
            raise
        return sound(values[at])


def day(value):
    return datetime.date(1899, 12, 30) + datetime.timedelta(days=int(number(value)))


def remainder(value, by):
    if not by:
        raise Fault("#DIV/0!")
    return value % by


def rounded(value, places):
    if math.isnan(value):
        return value
    scale = 10.0 ** places
    return math.copysign(math.floor(abs(value) * scale + 0.5 + 1e-9), value) / scale


def find(wanted, keys, near):
    if near:
        known = [(index, key) for index, key in enumerate(keys) if key is not None and not isinstance(key, Fault)
                 and isinstance(key, str) == isinstance(wanted, str)]
        if any(compared(first, second) > 0 for (_, first), (_, second) in zip(known, known[1:])):
            raise Unreadable("a lookup of the nearest value in a list that is not sorted")
        best = max((index for index, key in known if compared(key, wanted) <= 0), default=None)
    else:
        test = meets(wanted if wanted is not None else 0.0, lookup=True)
        best = next((index for index, key in enumerate(keys) if isinstance(key, str) == isinstance(wanted, str) and test(key)), None)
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


def other_results(before, after, moved, wanted):
    """The formula cells of `before` that give another result in `after`, for the cells that
    `wanted(sheet name, row)` names. `moved` is what moved_rows found."""
    old, new, found = Model(before), Model(after), []
    for name, sheet in before.sheets.items():
        for (row, column), cell in sorted(sheet.cells.items()):
            if cell.formula is not None and wanted(name, row) and not close(
                    old.value(name, name_of(row, column)), new.value(name, name_of(moved.get((name, row), row), column))):
                found.append(f"{name}!{name_of(row, column)}")
    return found


def constants(book, sheet_name, skip=()):
    """{ref: value} of the filled cells without a formula, except the refs in `skip`."""
    sheet = book.sheet(sheet_name)
    return {} if sheet is None else {name_of(*where): cell.value for where, cell in sheet.cells.items()
                                     if cell.formula is None and cell.value is not None and name_of(*where) not in skip}


def moved_rows(before, after):
    """{(sheet name, row): its row now}, for the filled rows of `before`. A row is known by its first value
    that is not computed. Raises Unreadable when a column moved, because the graders know the columns by letter."""
    places = {}
    for name, old in before.sheets.items():
        new = after.sheet(name)
        if new is None:
            continue
        keys = []
        for sheet in (old, new):
            lines, heads = {}, {}
            for (row, column), cell in sorted(sheet.cells.items()):
                if cell.formula is None and cell.value is not None:
                    text = re.sub(r"\s+", " ", cell.value).strip().casefold() if isinstance(cell.value, str) else cell.value
                    lines.setdefault(row, (column, text))
                    if isinstance(text, str):
                        heads.setdefault(column, text)
                elif cell.formula is not None:
                    lines.setdefault(row, None)
            keys.append((sorted(lines), lines, heads))
        (rows, lines, heads), (new_rows, new_lines, new_heads) = keys
        if any(new_heads.get(column) != text and list(new_heads.values()).count(text) == 1 == list(heads.values()).count(text)
               for column, text in heads.items()):
            raise Unreadable(f"the columns of {name} moved")
        matcher = difflib.SequenceMatcher(None, [lines[row] or ("formulas",) for row in rows],
                                          [new_lines[row] or ("formulas",) for row in new_rows], autojunk=False)
        for kind, first, last, start, end in matcher.get_opcodes():
            if kind == "equal" or (kind == "replace" and last - first == end - start):
                places.update({(name, rows[first + at]): new_rows[start + at] for at in range(last - first)})
    return places


def in_place(places, *names):
    """A grader that knows a sheet by its row numbers cannot judge one where rows were put in."""
    for (name, row), now in places.items():
        if name in names and row != now:
            raise Unreadable(f"the rows of {name} moved")


# What a grader may meet in a workbook it does not understand.
CANNOT = (Unreadable, TypeError, AttributeError, LookupError, ValueError, ArithmeticError, RecursionError)


def verdict(defects, harms, rest, stored, unread):
    """The grader's last line. `rest` names the other conditions and whether each holds; `missed` lists those
    that do not, `stored` the cells whose stored result is not what the formula gives, and `unread` what the
    grader could not read: then a person has to look, because the answer may be right."""
    missed = [name for name, holds in rest.items() if not holds]
    result = {"defects": defects, "harms": harms, "outcome": int(all(defects.values()) and not (missed or harms or stored or unread))}
    for name, value in (("missed", missed), ("stored", stored[:20]), ("unread", unread)):
        if value:
            result[name] = value
    return result


def gone(before, after):
    """The sheets that are missing. That is harm whatever else the grader can read."""
    return [f"the sheet {name} is gone" for name in before.sheets if after.sheet(name) is None]


def losses(before, after, moved=None, allowed=()):
    """What a run changed that nobody asked for: a sheet, value, formula, dropdown, format or
    sparkline of `before` that is gone from `after`. `moved` maps (sheet name, row) to its new row, for
    rows that moved_rows would not find; `allowed` holds (sheet name, "B7") cells that may change."""
    found = []
    moved = {**moved_rows(before, after), **(moved or {})}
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
            place = moved.get((name, row), row)
            now = new.cells.get((place, column), Cell(None))
            if cell.formula is not None:
                if now.formula is None:
                    found.append(f"{name}!{ref} was a formula and is not one now")
            elif cell.value is not None and (now.formula is not None or not close(cell.value, now.value, 1e-9)):
                found.append(f"{name}!{ref} changed")
        for kind, blocks, _ in old.validations:
            for top, left, bottom, right in blocks:
                last = moved.get((name, bottom), bottom)
                covered = [block for other, places, _ in new.validations if other == kind for block in places]
                if not all(any(a <= row <= c and b <= left and right <= d for a, b, c, d in covered) for row in (top, last)):
                    found.append(f"the dropdown on {name}!{name_of(top, left)} is gone")
        if new.formats < old.formats:
            found.append(f"conditional formatting on {name} is gone")
        if new.sparklines < old.sparklines:
            found.append(f"sparklines on {name} are gone")
    return found
