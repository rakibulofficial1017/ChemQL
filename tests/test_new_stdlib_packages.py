"""Regression tests for the 8 stdlib packages that were documented in
help{stdlib} but had no corresponding .cql implementation file: optimize,
spectra, ml, templates, diff, toml, xmldoc, quantities."""
import math

import pytest

import chemql


@pytest.fixture(autouse=True)
def _fresh_state():
    chemql.process_lines(["algebra reset"])
    yield


def q(line):
    return chemql.process_inline(line)


def ql(lines):
    return chemql.process_lines(lines)


# --- optimize -----------------------------------------------------------

def test_optimize_loads_and_matches_documented_example():
    ql(["load optimize"])
    result = q('optimize::fit_model{"a * exp(-k * x)", {"a": 1, "k": 0.1}, '
               '[0,1,2,3], [5, 3.03, 1.84, 1.11]}')
    assert result["parameters"]["a"] == pytest.approx(5.0, rel=0.05)
    assert result["parameters"]["k"] == pytest.approx(0.5, rel=0.05)
    assert result["r_squared"] > 0.99


def test_optimize_linear_fit_and_interpolate():
    ql(["load optimize"])
    fit = q("optimize::linear_fit{[0,1,2,3],[1,3,5,7]}")
    assert fit["slope"] == pytest.approx(2.0)
    assert fit["intercept"] == pytest.approx(1.0)
    assert q("optimize::interpolate{[0,1,2],[0,10,20],1.5}") == pytest.approx(15.0)


# --- spectra --------------------------------------------------------------

def test_spectra_loads_and_matches_documented_example():
    ql(["load spectra"])
    assert q("spectra::find_peaks{[0, 2, 1, 3, 0]}") == [1, 3]


def test_spectra_fft_round_trip():
    ql(["load spectra"])
    original = [1, 2, 3, 4]
    restored = q("spectra::ifft{spectra::fft{[1,2,3,4]}}")
    for a, b in zip(original, restored):
        assert abs(b.real - a) < 1e-9
        assert abs(b.imag) < 1e-9


# --- ml --------------------------------------------------------------------

def test_ml_loads_and_kmeans_separates_clusters():
    ql(["load ml"])
    ql(["let points = [[0,0],[0,1],[10,10],[10,11],[1,0]]"])
    result = q("ml::kmeans{points, 2, 42}")
    assert len(set(result["labels"])) == 2
    # The two points near the origin must share a label, distinct from the
    # two points near (10, 10).
    assert result["labels"][0] == result["labels"][1] == result["labels"][4]
    assert result["labels"][2] == result["labels"][3]
    assert result["labels"][0] != result["labels"][2]


def test_ml_linear_regression_and_metrics():
    ql(["load ml"])
    fit = q("ml::linear_regression_multi{[[1],[2],[3],[4]], [3,5,7,9]}")
    assert fit["coefficients"][0] == pytest.approx(2.0)
    assert fit["intercept"] == pytest.approx(1.0)
    assert q("ml::r2_score{[1,2,3],[1,2,3]}") == 1.0
    assert q("ml::accuracy{[1,0,1,1,0],[1,0,0,1,0]}") == pytest.approx(0.8)


# --- templates --------------------------------------------------------------

def test_templates_render_matches_documented_example():
    ql(["load templates"])
    ql(["let values = {'name': 'Ada'}"])
    assert q('templates::render{"Hello $name!", values}') == "Hello Ada!"


def test_templates_render_safe_and_placeholders():
    ql(["load templates"])
    assert q('templates::placeholders{"$a and $${b} and $a"}') == ["a", "b"]
    assert q('templates::render_safe{"Hi $name, bye $other", {"name": "Bob"}}') \
        == "Hi Bob, bye $other"


# --- diff --------------------------------------------------------------------

def test_diff_summary_matches_documented_example():
    ql(["load diff"])
    assert q('diff::summary{"a\\nb", "a\\nc"}') == {
        "added": 1, "removed": 1, "unchanged": 1,
    }


def test_diff_similarity_and_close_matches():
    ql(["load diff"])
    assert 0 < q('diff::similarity{"hello","hallo"}') < 1
    assert "apple" in q("diff::close_matches{'aple', ['apple','orange','grape']}")


# --- toml --------------------------------------------------------------------

def test_toml_parse_matches_documented_example():
    ql(["load toml"])
    result = q('toml::parse{"name = \\"demo\\"\\nversion = 2"}')
    assert result == {"name": "demo", "version": 2}


def test_toml_round_trip_through_dumps_and_parse():
    ql(["load toml"])
    ql(['let data = {"name": "demo", "count": 3, "nested": {"x": 1}}'])
    dumped = q("toml::dumps{data}")
    assert isinstance(dumped, str)
    ql([f"let roundtrip = toml::parse{{{dumped!r}}}"])
    assert q("roundtrip") == {"name": "demo", "count": 3, "nested": {"x": 1}}


def test_toml_is_valid():
    ql(["load toml"])
    assert q('toml::is_valid{"a = 1"}') is True
    assert q('toml::is_valid{"a = ["}') is False


# --- xmldoc --------------------------------------------------------------------

def test_xmldoc_text_of_matches_documented_example():
    ql(["load xmldoc"])
    assert q('xmldoc::text_of{"<a><b>hi</b></a>", "b"}') == "hi"


def test_xmldoc_find_all_preserves_document_order():
    ql(["load xmldoc"])
    result = q(
        'xmldoc::find_all{'
        '"<root><a><item>1</item><b><item>2</item></b></a><item>3</item></root>", '
        '".//item"}'
    )
    assert [node["text"] for node in result] == ["1", "2", "3"]


def test_xmldoc_round_trip_through_to_xml():
    ql(["load xmldoc"])
    ql(['let node = xmldoc::parse{"<a><b>hi</b><c/></a>"}'])
    assert q("xmldoc::to_xml{node}") == "<a><b>hi</b><c /></a>"


# --- quantities --------------------------------------------------------------------

def test_quantities_ideal_gas_pressure_matches_documented_example():
    ql(["load quantities"])
    result = q("quantities::ideal_gas_pressure{1 mol, 273.15 K, 22.414 L}")
    assert result.value_in("kPa") == pytest.approx(101.3, abs=0.1)


def test_quantities_heat_energy_is_consistent_across_temperature_units():
    ql(["load quantities"])
    in_kelvin = q("quantities::heat_energy{100 g, quantities::WATER_SPECIFIC_HEAT, 10 K}")
    in_celsius = q("quantities::heat_energy{100 g, quantities::WATER_SPECIFIC_HEAT, 10 °C}")
    in_fahrenheit = q("quantities::heat_energy{100 g, quantities::WATER_SPECIFIC_HEAT, 18 degF}")
    assert in_kelvin.value_in("J") == pytest.approx(4184, rel=1e-6)
    assert in_celsius.value_in("J") == pytest.approx(4184, rel=1e-6)
    assert in_fahrenheit.value_in("J") == pytest.approx(4184, rel=1e-6)


# --- regression test for the root-cause bug all of this surfaced ------------

def test_comment_apostrophe_inside_python_block_does_not_corrupt_strings():
    """A `#` comment containing an apostrophe (e.g. "node's children") used
    to be mistaken for the start of a single-quoted string by the "text"name
    juxtaposition pass, desynchronizing quote-pair tracking for the rest of
    the Python block and silently corrupting unrelated string literals later
    in the same file."""
    chemql.process_lines([
        "[[[",
        "# this test's comment has an apostrophe",
        "_regression_value = 'abc'",
        "_regression_dict = {'key': 'value'}",
        "]]]",
    ])
    assert chemql.python_globals["_regression_value"] == "abc"
    assert chemql.python_globals["_regression_dict"] == {"key": "value"}
