"""Tests for the status rules in schema.py (ExtractedField, MaterialComponent).

Each invalid case breaks exactly one rule. assert_one_error() checks that exactly
one validation error is raised and that its message names the intended rule, so a
test can't pass because some other rule happened to fail.
"""

import pytest
from pydantic import ValidationError

from trade_compliance_agent.schema import ExtractedField, MaterialComponent

EVIDENCE = {"quote": "Weight 133 lb (60 kg)", "page": 1}


def found(**overrides) -> dict:
    return {"status": "found", "value": "133 lb (60 kg)", "candidates": [], "evidence": [EVIDENCE], **overrides}


def not_stated(**overrides) -> dict:
    return {"status": "not_stated", "value": None, "candidates": [], "evidence": [], **overrides}


def ambiguous(**overrides) -> dict:
    return {"status": "ambiguous", "value": None, "candidates": ["recycled plastic", "cedar"],
            "evidence": [EVIDENCE], **overrides}


def assert_one_error(data: dict, match: str, model=ExtractedField) -> ValidationError:
    with pytest.raises(ValidationError, match=match) as exc_info:
        model.model_validate(data)
    assert exc_info.value.error_count() == 1, exc_info.value
    return exc_info.value


# --- found ------------------------------------------------------------------

def test_01_found_valid():
    field = ExtractedField.model_validate(found())
    assert field.value == "133 lb (60 kg)"


def test_02_found_value_none():
    assert_one_error(found(value=None), "status='found' requires a non-null value")


def test_03_found_has_candidates():
    assert_one_error(found(candidates=["133 lb"]), "status='found' requires empty candidates")


def test_04_found_no_evidence():
    assert_one_error(found(evidence=[]), "status='found' requires at least 1 evidence item")


# --- not_stated -------------------------------------------------------------

def test_05_not_stated_valid():
    field = ExtractedField.model_validate(not_stated())
    assert field.value is None


def test_06_not_stated_has_value():
    assert_one_error(not_stated(value="133 lb"), "status='not_stated' requires value=null")


def test_07_not_stated_has_candidates():
    assert_one_error(not_stated(candidates=["133 lb"]), "status='not_stated' requires empty candidates")


def test_08_not_stated_has_evidence():
    assert_one_error(not_stated(evidence=[EVIDENCE]), "status='not_stated' requires empty evidence")


# --- ambiguous --------------------------------------------------------------

def test_09_ambiguous_valid():
    field = ExtractedField.model_validate(ambiguous())
    assert field.candidates == ["recycled plastic", "cedar"]


def test_10_ambiguous_has_value():
    assert_one_error(ambiguous(value="cedar"), "status='ambiguous' requires value=null")


def test_11_ambiguous_zero_candidates():
    assert_one_error(ambiguous(candidates=[]), "status='ambiguous' requires at least 2 candidates")


def test_12_ambiguous_one_candidate():
    assert_one_error(ambiguous(candidates=["cedar"]), "status='ambiguous' requires at least 2 candidates")


def test_13_ambiguous_no_evidence():
    assert_one_error(ambiguous(evidence=[]), "status='ambiguous' requires at least 1 evidence item")


# --- edge cases (decided: both fail) ----------------------------------------

@pytest.mark.parametrize("blank", ["", "   "])
def test_14_found_empty_or_whitespace_value(blank):
    assert_one_error(found(value=blank), "status='found' requires a non-empty value")


def test_15_ambiguous_identical_candidates():
    assert_one_error(ambiguous(candidates=["cedar", "cedar"]), "status='ambiguous' requires distinct candidates")


# --- structure --------------------------------------------------------------

def test_16_extra_field():
    error = assert_one_error(found(confidence=0.9), "Extra inputs are not permitted")
    assert error.errors()[0]["loc"] == ("confidence",)


def test_17_unknown_status():
    error = assert_one_error(found(status="unknown"), "Input should be 'found', 'not_stated' or 'ambiguous'")
    assert error.errors()[0]["loc"] == ("status",)


def test_18_material_component_with_invalid_material():
    data = {"component": "frame", "material": found(evidence=[])}
    error = assert_one_error(data, "status='found' requires at least 1 evidence item", model=MaterialComponent)
    assert error.errors()[0]["loc"] == ("material",)
