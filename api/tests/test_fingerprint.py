from decimal import Decimal

from app.fingerprint import fingerprint, wants_specific_order


def test_identical_rows_agree():
    assert fingerprint([(1, "a")]) == fingerprint([(1, "a")])


def test_numeric_types_do_not_matter():
    assert fingerprint([(20000,)]) == fingerprint([(Decimal("20000"),)])
    assert fingerprint([(20000,)]) == fingerprint([(20000.0,)])
    assert fingerprint([(Decimal("1.50"),)]) == fingerprint([(1.5,)])


def test_tiny_float_drift_is_tolerated():
    assert fingerprint([(1234.56789,)]) == fingerprint([(1234.567891,)])


def test_real_differences_are_not_tolerated():
    assert fingerprint([(1234.56,)]) != fingerprint([(1234.57,)])
    assert fingerprint([(7232221.04,)]) != fingerprint([(7699826.54,)])


def test_negative_zero_equals_zero():
    assert fingerprint([(-0.0,)]) == fingerprint([(0,)])


def test_row_order_ignored_by_default():
    assert fingerprint([(1,), (2,)]) == fingerprint([(2,), (1,)])


def test_row_order_respected_when_asked():
    a = fingerprint([(1,), (2,)], ordered=True)
    b = fingerprint([(2,), (1,)], ordered=True)
    assert a != b


def test_column_order_ignored_by_default():
    assert fingerprint([("paid", 16001)]) == fingerprint([(16001, "paid")])


def test_column_order_respected_when_asked():
    a = fingerprint([("paid", 16001)], column_order_matters=True)
    b = fingerprint([(16001, "paid")], column_order_matters=True)
    assert a != b


def test_column_order_insensitivity_can_collide():
    # Documented cost of the loosest rule: these are different results that
    # fingerprint the same. Accepted because candidates legitimately differ in
    # column order far more often than two answers collide like this.
    assert fingerprint([(1, 2)]) == fingerprint([(2, 1)])


def test_nulls_are_distinct_from_empty_string_and_zero():
    assert fingerprint([(None,)]) != fingerprint([("",)])
    assert fingerprint([(None,)]) != fingerprint([(0,)])


def test_whitespace_is_trimmed():
    assert fingerprint([("paid",)]) == fingerprint([("  paid  ",)])


def test_empty_result_is_stable_and_distinct():
    assert fingerprint([]) == fingerprint([])
    assert fingerprint([]) != fingerprint([(None,)])


def test_row_count_matters():
    assert fingerprint([(1,)]) != fingerprint([(1,), (1,)])


def test_detects_order_by():
    assert wants_specific_order("select * from sales.orders order by placed_at") is True
    assert wants_specific_order("select * from sales.orders") is False
    assert wants_specific_order("not sql") is False
