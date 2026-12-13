from sheet import Sheet, CellError


def test_numbers_and_text():
    s = Sheet()
    s.set("A1", "42")
    s.set("a2", "hello")
    assert s.value("A1") == 42.0
    assert s.value("A2") == "hello"
    assert s.value("B9") is None
    assert s.raw("A2") == "hello"


def test_simple_formula():
    s = Sheet()
    s.set("A1", "2")
    s.set("A2", "3")
    s.set("A3", "=A1*A2+1")
    assert s.value("A3") == 7.0
    assert s.display("A3") == "7"


def test_recalculation():
    s = Sheet()
    s.set("A1", "1")
    s.set("B1", "=A1+1")
    s.set("C1", "=B1*10")
    s.set("A1", "5")
    assert s.value("C1") == 60.0


def test_sum_range():
    s = Sheet()
    for i in range(1, 5):
        s.set(f"A{i}", str(i))
    s.set("B1", "=SUM(A1:A4)")
    assert s.value("B1") == 10.0


def test_div_zero():
    s = Sheet()
    s.set("A1", "=1/0")
    assert s.value("A1") == CellError("#DIV/0!")
    assert s.display("A1") == "#DIV/0!"


def test_cycle():
    s = Sheet()
    s.set("A1", "=B1")
    s.set("B1", "=A1")
    assert s.value("A1") == "#CYCLE!"


def test_concat():
    s = Sheet()
    s.set("A1", "2,5")
    s.set("A2", '="x="&A1')
    assert s.value("A2") == "x=2.5"


def test_invalid_ref():
    s = Sheet()
    try:
        s.set("AA1", "1")
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def test_csv_roundtrip():
    s = Sheet()
    s.set("A1", "1")
    s.set("B2", "=A1+1")
    assert s.to_csv() == "1,\n,2\n"
    t = Sheet.from_csv("1,\r\n,=A1+1\r\n")
    assert t.value("B2") == 2.0


def test_display_fraction():
    s = Sheet()
    s.set("A1", "=1/3")
    assert s.display("A1") == "0.3333333333"
