# SPEC — `sheet`: a small spreadsheet engine (v1)

Build a Python package named `sheet` (a folder `sheet/` with `__init__.py`).
Python 3.10+, **standard library only**, no I/O except what is listed below.
`from sheet import Sheet, CellError` must work. The internal design is yours.

## 1. Cells and references

- A cell reference is one column letter `A`–`Z` followed by a row number `1`–`999`
  (no leading zeros): `A1`, `Z999`. Input is case-insensitive (`b7` = `B7`).
- In the public API an invalid reference (`AA1`, `A0`, `A1000`, `A01`, `1A`, `""`)
  raises `ValueError`.

## 2. Public API

```python
class CellError:
    code: str                    # one of the codes in section 6
    # CellError("#DIV/0!") == CellError("#DIV/0!")  -> True
    # CellError("#DIV/0!") == "#DIV/0!"             -> True
    # str(CellError("#DIV/0!")) == "#DIV/0!"

class Sheet:
    def set(self, ref: str, raw: str) -> None      # raw "" clears the cell; non-str raw -> TypeError
    def raw(self, ref: str) -> str                 # stored raw text, "" if empty
    def value(self, ref: str)                      # None | float | str | CellError
    def display(self, ref: str) -> str             # see section 7
    def cells(self) -> list[str]                   # non-empty refs, sorted by row, then column
    def to_csv(self) -> str                        # see section 8
    @classmethod
    def from_csv(cls, text: str) -> "Sheet"        # see section 8
```

`value()` and `display()` must always reflect the current raw contents of every cell
(lazy or eager recalculation is your choice).

## 3. Raw contents

- `raw` starting with `=` is a **formula** (section 4).
- `raw` starting with `'` is **text** without the leading apostrophe (`"'=5"` -> text `"=5"`).
- Otherwise, if `raw.strip()` matches `^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$`
  it is a **number** (float). If it matches `^[+-]?\d+,\d+$` it is a number with a
  decimal comma: `"2,5"` -> `2.5`, `"1,000"` -> `1.0`.
- Anything else is **text**, kept exactly as given (not stripped).
- `value()` of an empty cell is `None`; of a number, a float; of text, the str.

## 4. Formulas

Whitespace may appear between tokens. Function names, `TRUE`/`FALSE` and references are
case-insensitive.

Tokens:
- number: `\d+(\.\d*)?([eE][+-]?\d+)?` or `\.\d+([eE][+-]?\d+)?` (decimal **dot** only)
- string: `"..."`, a doubled quote `""` inside is one `"`
- `TRUE` = 1, `FALSE` = 0
- reference `A1`, range `A1:B3` (corners in any order: `B3:A1` = `A1:B3`)
- function call `NAME(arg, arg, ...)`
- operators and parentheses

Precedence, lowest first:

| level | operators | associativity |
|---|---|---|
| 1 | `=` `<>` `<` `>` `<=` `>=` | left |
| 2 | `&` (text concatenation) | left |
| 3 | `+` `-` | left |
| 4 | `*` `/` | left |
| 5 | unary `+` `-` | prefix |
| 6 | `^` | **right**, and binds tighter than unary minus |

So `-2^2` = `-4`, `2^3^2` = `512`, `2^-1` = `0.5`, `1<2<3` = `(1<2)<3` = `1`.
A formula that does not match this grammar (including `=` alone, trailing tokens,
unbalanced parentheses, unterminated string) evaluates to `#PARSE!`.

A reference whose letters/digits do not form a valid cell (e.g. `AA1`, `A0`, `A1000`)
is still parsed as a reference and evaluates to `#REF!`.

## 5. Evaluation rules

- **Empty cell**: `0` in arithmetic and comparison against a number, `""` in `&`
  and in comparison against text.
- **Arithmetic** (`+ - * / ^`, unary): text operand -> `#VALUE!`.
  Division by zero (including `0^-1`) -> `#DIV/0!`. A non-finite result
  (overflow, complex result such as `(-8)^0.5`) -> `#NUM!`.
- **`&`**: both sides converted to text; numbers use the display format (section 7).
- **Comparison**: number vs number numerically (plain float semantics),
  text vs text case-insensitively (`str.casefold`), number vs text -> `#VALUE!`.
  Result is `1.0` (true) or `0.0` (false).
- A bare range outside a function argument (`=A1:A3`, `=A1:A3+1`) -> `#VALUE!`.
- **Errors propagate**: an operator or function with an error operand returns that error;
  if several, the first in left-to-right order (cells of a range in row-major order).

### Functions

| function | rule |
|---|---|
| `SUM(...)`, `MIN(...)`, `MAX(...)`, `AVG(...)` | at least 1 argument. Values coming from **references** (single cells or ranges) that are text or empty are ignored. An argument that is an **expression** (not a bare reference) yielding text -> `#VALUE!`. `MIN`/`MAX` with no numbers -> `0`. `AVG` with no numbers -> `#DIV/0!`. |
| `COUNT(...)` | at least 1 argument; number of numeric values among all arguments; text never raises. |
| `IF(c, a, b)` | exactly 3 arguments. `c` text -> `#VALUE!`; non-zero -> `a`, zero -> `b`. **Only the chosen branch is evaluated** (an error in the other branch does not matter). |
| `LEN(x)` | exactly 1 argument; length of the text form of `x` (numbers in display format, empty = 0). A range -> `#VALUE!`. |

Unknown function name -> `#NAME?` (raised when the call is evaluated).
Wrong number of arguments -> `#VALUE!`. A range given to a function not listed as
accepting references (`LEN`, `IF` condition) -> `#VALUE!`.

### Cycles

Dependencies are **static**: every reference in a formula (all branches, every cell of a
range) is a dependency. Every cell that lies on a dependency cycle (including a cell
referring to itself) has value `#CYCLE!`. Other cells that use such a cell get
`#CYCLE!` through normal error propagation.

### Size and speed

- A chain of 900 cells (`A1` = `1`, `A2` = `=A1+1`, ..., `A900` = `=A899+1`) must evaluate
  correctly (`A900` = `900`) — note Python's default recursion limit.
- After building that chain, `set("A1", "10")` followed by `value("A900")` must return
  `909` in under 1 second. Filling 2,000 cells with formulas and reading them all must
  take under 2 seconds.

## 6. Error codes

`#DIV/0!` `#VALUE!` `#REF!` `#NAME?` `#PARSE!` `#CYCLE!` `#NUM!`

## 7. Display format

- empty -> `""`; text -> the text; error -> its code.
- number: `-0.0` -> `"0"`; if integral and `abs(x) < 1e15` -> `str(int(x))` (`"3"`, `"-2"`);
  otherwise `format(x, ".10g")` (`"0.3333333333"`, `"2.5"`, `"1e+20"`).

## 8. CSV

- `to_csv()`: the rectangle from `A1` to (largest used column, largest used row), where
  "used" means non-empty raw. Each field is the cell's display string. Written with
  `csv.writer(..., lineterminator="\n")` (minimal quoting); every row ends with `\n`.
  An empty sheet gives `""`.
- `from_csv(text)`: accepts a leading BOM and CRLF line endings. Row *i*, field *j*
  becomes the raw of the cell at row *i*, column *j* (fields equal to `""` are skipped).
  More than 26 columns or 999 rows -> `ValueError`.
