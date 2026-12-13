import tokenize
from pathlib import Path

import benchlib


def test_mutation_comparison():
    src = "if a < b:\n    pass\n"
    cands = benchlib.mutation_candidates(src)
    assert len(cands) == 1
    line_no, cs, ce, op = cands[0]
    assert op == "<"
    assert line_no == 1
    assert src.splitlines()[0][cs:ce] == "<"


def test_mutation_minus():
    src = "total = value - 1\n"
    cands = benchlib.mutation_candidates(src)
    assert any(op == "-" for _, _, _, op in cands)


def test_operators_in_strings_and_comments_never_mutated():
    src = 'x = "+"  # comment < > ==\n'
    assert benchlib.mutation_candidates(src) == []


def test_import_decorator_assert_print_lines_skipped():
    src = "import os\nfrom x import y\n@dec\nassert a < b\nprint(c < d)\ndef f():\n    return 1 + 1\n"
    cands = benchlib.mutation_candidates(src)
    assert len(cands) == 1
    assert cands[0] == (7, 13, 14, "+")


def test_mutated_source_compiles_and_differs_exactly_one_line():
    src = "a = 1 + 2\nb = 10 - 3\nc = 4 * 5\n"
    res = benchlib.mutate_source(src, seed=123)
    assert res is not None
    new_src, info = res
    compile(new_src, "<m>", "exec")
    old_lines = src.splitlines()
    new_lines = new_src.splitlines()
    diffs = [(o, n) for o, n in zip(old_lines, new_lines) if o != n]
    assert len(diffs) == 1
    assert info["op_to"] == benchlib.MUTATION_MAP[info["op_from"]]
    assert info["mutated_line"] != info["original_line"]


def test_same_seed_same_result():
    src = "x = 1 + 2 - 3\n"
    r1 = benchlib.mutate_source(src, seed=99)
    r2 = benchlib.mutate_source(src, seed=99)
    assert r1 == r2


def test_pick_mutation_file_ties_and_exclusions():
    files = {
        "sub/a.py": "x = 1 + 1\n",
        "sub/b.py": "y = 2 - 1\n",
        "sub/__init__.py": "z = 3 + 3\n",
        "tests/c.py": "w = 4 + 4\n",
        "d.md": "not python\n",
    }
    assert benchlib.pick_mutation_file(files) == "sub/a.py"


def test_pick_mutation_file_none():
    files = {"a.py": "x = 1\n", "b.py": "y = 2\n"}
    assert benchlib.pick_mutation_file(files) is None


def test_is_test_path_cases():
    assert benchlib.is_test_path("tests/test_foo.py")
    assert benchlib.is_test_path("src/test/utils.py")
    assert benchlib.is_test_path("tests_visible/any.py")
    assert benchlib.is_test_path("tests_hidden/any.py")
    assert benchlib.is_test_path("src/test_foo.py")
    assert benchlib.is_test_path("src/foo_test.py")
    assert benchlib.is_test_path("foo_test.py")
    assert not benchlib.is_test_path("src/foo.py")
    assert not benchlib.is_test_path("src/testing/foo.py")
    assert not benchlib.is_test_path("src/notatest.py")


def test_code_lines():
    src = "x = 1\n\n   \n# comment\n  # indented comment\ny = 2\n"
    assert benchlib.code_lines(src) == ["x = 1", "y = 2"]


def test_hand_written_counting():
    files = {
        "b.py": "z = 3\n",
        "a.py": "x = 1\n# c\n\ny = 2\n",
    }
    known = {"x = 1"}
    count, entries = benchlib.hand_written(files, known)
    assert count == 2
    assert entries == [("a.py", "y = 2"), ("b.py", "z = 3")]


def test_parse_junit_single_testsuite():
    xml = '<testsuite tests="10" failures="2" errors="1" skipped="3"/>'
    res = benchlib.parse_junit(xml)
    assert res == {"total": 10, "passed": 4, "failed": 2, "errors": 1, "skipped": 3}


def test_parse_junit_testsuites_root():
    xml = (
        '<testsuites>'
        '<testsuite tests="4" failures="1" errors="0" skipped="1"/>'
        '<testsuite tests="6" failures="0" errors="2" skipped="0"/>'
        '</testsuites>'
    )
    res = benchlib.parse_junit(xml)
    assert res == {"total": 10, "passed": 6, "failed": 1, "errors": 2, "skipped": 1}


def test_run_pytest_passing_and_failing(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "test_demo.py").write_text(
        "def test_pass():\n    assert True\n\ndef test_fail():\n    assert False\n",
        encoding="utf-8",
    )
    res = benchlib.run_pytest(str(proj), "test_demo.py", timeout=60)
    assert res["timed_out"] is False
    assert res["returncode"] == 1
    assert res["total"] == 2
    assert res["passed"] == 1
    assert res["failed"] == 1
    assert res["errors"] == 0
    assert res["skipped"] == 0


def test_copy_tree_skipping(tmp_path):
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    (src / "keep.py").write_text("x = 1\n", encoding="utf-8")
    (src / "skip_me.py").write_text("y = 2\n", encoding="utf-8")
    pycache = src / "__pycache__"
    pycache.mkdir()
    (pycache / "x.cpython-311.pyc").write_text("binary", encoding="utf-8")
    writer = src / "_writer"
    writer.mkdir()
    (writer / "w.txt").write_text("w\n", encoding="utf-8")
    benchlib.copy_tree(str(src), str(dst), skip=("__pycache__", "_writer", "skip_me.py"))
    assert (dst / "keep.py").exists()
    assert not (dst / "skip_me.py").exists()
    assert not (dst / "__pycache__").exists()
    assert not (dst / "_writer").exists()


def test_mutation_candidates_tokenize_error(monkeypatch):
    def boom(*args, **kwargs):
        raise tokenize.TokenError("fake")

    monkeypatch.setattr(benchlib.tokenize, "generate_tokens", boom)
    assert benchlib.mutation_candidates("x = 1 + 2\n") == []


def test_structure_metrics_and_score():
    good = {
        "sheet/a.py": "def f(x):\n    return x + 1\n",
        "sheet/b.py": "def g(y):\n    if y:\n        return 1\n    return 2\n",
        "sheet/c.py": "def h():\n    return 3\n",
        "tests/test_a.py": "def test_x():\n    assert True\n",
    }
    m = benchlib.structure_metrics(good)
    assert m["modules"] == 3 and m["functions"] == 3 and m["parse_errors"] == 0
    assert benchlib.structure_score(m) == 10.0
    bad = {"sheet/one.py": "def big(x):\n" + "".join(f"    if x == {i}:\n        x += 1\n" for i in range(40)) + "    return x\n"}
    mb = benchlib.structure_metrics(bad)
    assert mb["max_func_len"] > 60 and mb["max_complexity"] > 15
    assert benchlib.structure_score(mb) < 5


def test_iter_mutations_compile_and_change_one_line():
    src = "def f(a, b):\n    if a < b:\n        return a + b\n    return a - b\n"
    muts = list(benchlib.iter_mutations(src, 7))
    assert muts
    for new_src, info in muts:
        compile(new_src, "<m>", "exec")
        diff = [i for i, (x, y) in enumerate(zip(src.splitlines(), new_src.splitlines())) if x != y]
        assert len(diff) == 1 and info["line_no"] == diff[0] + 1
