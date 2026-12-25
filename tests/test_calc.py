import pytest

from korosuke.tools.calc import CalcError, format_number, parse_expression, safe_eval


@pytest.mark.parametrize("text,expected", [
    ("what is 25 times 4", 100),
    ("calculate 15 percent of 240", 36),
    ("how much is 1,200 divided by 12", 100),
    ("add 45 and 78", 123),
    ("square root of 144", 12),
    ("what's 3 plus 5", 8),
    ("compute 2 to the power of 10", 1024),
    ("multiply 6 by 7", 42),
    ("subtract 5 from 20", 15),
    ("what is 7 x 8", 56),
    ("(3+4)*2", 14),
    ("9 squared", 81),
])
def test_spoken_math(text, expected):
    assert safe_eval(parse_expression(text)) == pytest.approx(expected)


def test_no_math_returns_none():
    assert parse_expression("tell me a joke") is None


@pytest.mark.parametrize("bad", ["__import__('os')", "open('x')", "2 ** 99999", "1/0", "a + 1", "[1,2]"])
def test_safe_eval_rejects(bad):
    with pytest.raises(CalcError):
        safe_eval(bad)


def test_format_number():
    assert format_number(36.0) == "36"
    assert format_number(1 / 3) == "0.3333333333"
