from types import SimpleNamespace

import chemql
import pytest
from prompt_toolkit.document import Document


def test_balance_stoichiometry_returns_minimal_reaction_coefficients():
    reaction = chemql.balance_stoichiometry(["O2", "H2"], ["H2O"], True)

    assert isinstance(reaction, chemql.Reaction)
    assert [part["stoichiometric_coefficient"] for part in reaction.reactants] == [1, 2]
    assert [part["stoichiometric_coefficient"] for part in reaction.products] == [2]
    assert reaction.reversible is True

    grouped = chemql.balance_stoichiometry(
        ["Ca(OH)2", "H3PO4"],
        ["Ca3(PO4)2", "H2O"],
    )
    assert [
        part["stoichiometric_coefficient"]
        for part in grouped.reactants + grouped.products
    ] == [3, 2, 1, 6]


def test_balance_syntax_infers_direction_from_arrow_and_honors_comments(capsys):
    chemql.process_lines(["balance O2 + H2 -> H2O //reversible"])
    assert "1 O₂ + 2 H₂ → 2 H₂O" in capsys.readouterr().out

    reaction = chemql.execute_query_text(
        "balance O2 + H2 <-> H2O //irreversible"
    )
    assert isinstance(reaction, chemql.Reaction)
    assert reaction.reversible is True
    assert "1 O₂ + 2 H₂ ⇌ 2 H₂O" in str(reaction)


def test_balance_command_accepts_multiple_species_on_both_sides():
    reaction = chemql.execute_query_text("balance O2 + CH4 -> CO2 + H2O")

    assert isinstance(reaction, chemql.Reaction)
    assert [item["stoichiometric_coefficient"] for item in reaction.reactants] == [2, 1]
    assert [item["stoichiometric_coefficient"] for item in reaction.products] == [1, 2]
    assert "2 O₂ + CH₄ → CO₂ + 2 H₂O" in str(reaction)


def test_balance_stoichiometry_rejects_invalid_formula():
    try:
        chemql.balance_stoichiometry(["Xx2"], ["H2"])
    except ValueError as exc:
        assert "Unknown element" in str(exc)
    else:
        raise AssertionError("Unknown elements must be rejected")


def test_findre_searches_reactions_by_id_and_projects_attributes():
    result = chemql.execute([
        "findre", "RHEA:10000", "return", "id", "name", "source"
    ])

    assert result["id"] == ["RHEA:10000"]
    assert result["name"]
    assert "rhea-db.org/rhea/10000" in result["source"][0]


def test_findre_reports_missing_reaction():
    result = chemql.execute(["findre", "reaction-not-in-dataset"])

    assert result == "Could not find reaction `reaction-not-in-dataset`"


def test_reaction_preserves_unknown_direction_as_undirected_equation():
    reaction = next(
        reaction for reaction in chemql.REACTIONS
        if reaction.id == "RHEA:10000"
    )

    assert reaction.reversible is None
    assert " = " in reaction.equation
    assert "ΔH=" not in reaction.equation
    assert "rhea-db.org/rhea/10000" in reaction.source


def test_reaction_temperature_units_and_aliases():
    chemql.execute(["set", "temperature", "0C"])
    assert chemql.reaction_state["temperature_k"] == 273.15

    chemql.execute(["set", "temperature", "0F"])
    assert abs(chemql.reaction_state["temperature_k"] - 255.3722222) < 0.001

    chemql.execute(["set", "temperature", "0K"])
    assert chemql.reaction_state["temperature_k"] == 0

    chemql.execute(["set", "temperature", "standard"])
    assert chemql.reaction_state["temperature_k"] == 273.15

    chemql.execute(["set", "temperature", "room"])
    assert chemql.reaction_state["temperature_k"] == 298.15


def test_reaction_pressure_units_and_aliases():
    for unit in ("pa", "N/m^2", "Nm^-2"):
        chemql.execute(["set", "pressure", f"0{unit}"])
        assert chemql.reaction_state["pressure_pa"] == 0

    chemql.execute(["set", "pressure", "0bar"])
    assert chemql.reaction_state["pressure_pa"] == 0

    chemql.execute(["set", "pressure", "standard"])
    assert chemql.reaction_state["pressure_pa"] == 100000

    chemql.execute(["set", "pressure", "room"])
    assert chemql.reaction_state["pressure_pa"] == 101325


def test_catalyst_commands_and_react_returns_local_product():
    chemql.execute(["set", "catalysts", "iron", "zinc"])
    chemql.execute(["remove", "calatyst", "zinc"])
    chemql.execute(["add", "catalyst", "Vanadium oxide"])
    assert chemql.reaction_state["catalysts"] == ["iron", "Vanadium oxide"]

    chemql.execute(["set", "temperature", "723K"])
    chemql.execute(["set", "pressure", "20265000pa"])
    chemql.execute(["set", "catalysts", "iron"])
    product = chemql.execute(["react", "N2", "3H2"])

    assert isinstance(product, chemql.Molecule)
    assert product.formula == "NH3"


@pytest.mark.parametrize(
    "command",
    ["react 3H2 + N2", "react N2 + 3H2", "react N2 3H2"],
)
def test_react_matches_known_reaction_without_explicit_conditions(command, monkeypatch):
    monkeypatch.setitem(chemql.reaction_state, "temperature_k", None)
    monkeypatch.setitem(chemql.reaction_state, "pressure_pa", None)
    monkeypatch.setitem(chemql.reaction_state, "catalysts", [])

    product = chemql.execute_query_text(command)

    assert isinstance(product, chemql.Molecule)
    assert product.formula == "NH3"


def test_react_requires_recorded_catalysts():
    chemql.execute(["set", "temperature", "723K"])
    chemql.execute(["set", "pressure", "20265000pa"])
    chemql.execute(["set", "catalysts", "zinc"])

    result = chemql.execute(["react", "N2", "3H2"])

    assert result.startswith("No reaction matches")


def test_predict_returns_source_for_known_reaction_without_running_it():
    result = chemql.execute(["predict", "N2", "3H2"])

    assert isinstance(result, chemql.ReturnTable)
    assert result["name"] == ["Haber process"]
    assert "N₂ + 3 H₂ ⇌ 2 NH₃" in result["equation"][0]
    assert result["source"] == ["Industrial process reference"]


def test_predict_matches_scaled_stored_reaction_coefficients():
    result = chemql.execute(["predict", "2N2", "6H2"])

    assert isinstance(result, chemql.ReturnTable)
    assert result["name"] == ["Haber process"]


def test_predict_applies_limited_complete_combustion_rule():
    result = chemql.execute(["predict", "CH4", "O2"])

    assert isinstance(result, chemql.ReturnTable)
    assert result["name"] == ["Complete combustion (rule-based)"]
    assert "CH₄ + 2 O₂ → CO₂ + 2 H₂O" in result["equation"][0]
    assert result["source"] == ["ChemQL built-in rule"]
    assert "does not predict kinetics" in result["notes"][0]


@pytest.mark.parametrize(("reactants", "equation_fragment"), [
    (["H2", "F2"], "H₂ + F₂ → 2 HF"),
    (["H2", "Cl2"], "H₂ + Cl₂ → 2 HCl"),
    (["H2", "Br2"], "H₂ + Br₂ → 2 HBr"),
    (["H2", "I2"], "H₂ + I₂ → 2 HI"),
    (["H2O2"], "2 H₂O₂ → 2 H₂O + O₂"),
    (["CaCO3"], "CaCO₃ → CaO + CO₂"),
    (["NaHCO3"], "2 NaHCO₃ → Na₂CO₃ + CO₂ + H₂O"),
    (["KClO3"], "2 KClO₃ → 2 KCl + 3 O₂"),
    (["HCl", "NaOH"], "HCl + NaOH → NaCl + H₂O"),
    (["HCl", "KOH"], "HCl + KOH → KCl + H₂O"),
    (["HNO3", "NaOH"], "HNO₃ + NaOH → NaNO₃ + H₂O"),
    (["HNO3", "KOH"], "HNO₃ + KOH → KNO₃ + H₂O"),
    (["H2SO4", "NaOH"], "H₂SO₄ + 2 NaOH → Na₂SO₄ + 2 H₂O"),
    (["H2SO4", "KOH"], "H₂SO₄ + 2 KOH → K₂SO₄ + 2 H₂O"),
    (["H3PO4", "NaOH"], "H₃PO₄ + 3 NaOH → Na₃PO₄ + 3 H₂O"),
    (["H2SO4", "Al(OH)3"], "3 H₂SO₄ + 2 Al(OH)₃ → Al₂(SO₄)₃ + 6 H₂O"),
    (["Na2CO3", "HCl"], "Na₂CO₃ + 2 HCl → 2 NaCl + CO₂ + H₂O"),
    (["NH4Cl", "NaOH"], "NH₄Cl + NaOH → NaCl + NH₃ + H₂O"),
    (["Zn", "CuSO4"], "Zn + CuSO₄ → ZnSO₄ + Cu"),
    (["CaO", "H2O"], "CaO + H₂O → Ca(OH)₂"),
    (["C2H4", "Br2"], "C₂H₄ + Br₂ → C₂H₄Br₂"),
])
def test_predict_applies_additional_rule_families(reactants, equation_fragment):
    result = chemql.execute(["predict", *reactants])

    assert isinstance(result, chemql.ReturnTable)
    assert equation_fragment in result["equation"][0]
    assert result["source"] == ["ChemQL rule-based predictor"]
    assert "predict" in result["notes"][0]


@pytest.mark.parametrize(
    ("reactants", "equation_fragment"),
    [
        (["K2CO3", "HNO3"], "K₂CO₃ + 2 HNO₃ → 2 KNO₃ + CO₂ + H₂O"),
        (["C3H6", "Cl2"], "C₃H₆ + Cl₂ → C₃H₆Cl₂"),
        (["Mg", "H2SO4"], "Mg + H₂SO₄ → MgSO₄ + H₂"),
        (["AgNO3", "NaCl"], "AgNO₃ + NaCl → AgCl + NaNO₃"),
    ],
)
def test_predict_generalizes_reaction_families(reactants, equation_fragment):
    result = chemql.execute(["predict", *reactants])

    assert isinstance(result, chemql.ReturnTable)
    assert equation_fragment in result["equation"][0]
    assert result["source"] == ["ChemQL rule-based predictor"]


def test_predict_reports_no_net_reaction_when_double_displacement_products_are_soluble():
    result = chemql.execute(["predict", "NaCl", "KNO3"])

    assert result == "No net reaction: all possible products remain soluble."


def test_predict_keeps_grouped_formulas_intact_in_command_text():
    result = chemql.process_inline("predict H2SO4 + Al(OH)3")

    assert isinstance(result, chemql.ReturnTable)
    assert "Al₂(SO₄)₃" in result["equation"][0]


@pytest.mark.parametrize(
    ("reactants", "explanation"),
    [
        (["Cu", "HCl"], "copper does not displace hydrogen"),
        (["Ag", "CuSO4"], "silver does not displace copper"),
    ],
)
def test_predict_explains_common_non_displacement_reactions(reactants, explanation):
    result = chemql.execute(["predict", *reactants])

    assert isinstance(result, str)
    assert "No reaction predicted" in result
    assert explanation in result


def test_predict_table_wraps_to_terminal_width(monkeypatch):
    monkeypatch.setattr(
        chemql.shutil,
        "get_terminal_size",
        lambda fallback=(80, 24): SimpleNamespace(columns=48, lines=24),
    )
    result = chemql.execute(["predict", "C4H10", "O2"])
    rendered = str(result)

    assert "NAME:" in rendered
    assert "EQUATION:" in rendered
    assert "NOTES:" in rendered
    assert all(len(line) <= 48 for line in rendered.splitlines())


def test_predict_reports_unsupported_and_invalid_inputs():
    assert chemql.execute(["predict", "NaCl", "H2O"]).startswith("No supported prediction rule")
    assert chemql.execute(["predict", "Xx2", "O2"]).startswith("Cannot evaluate prediction rule")


def test_reaction_and_molecule_builtins_create_usable_values():
    reaction = chemql.process_inline('reaction{"H2 + O2 -> H2O"}')
    water = chemql.process_inline('molecule{"H2O"}')

    assert isinstance(reaction, chemql.Reaction)
    assert reaction.reversible is False
    assert reaction.atom_balance == {}
    assert isinstance(water, chemql.Molecule)
    assert water.formula == "H2O"


def test_reaction_builtin_rejects_malformed_equation():
    with pytest.raises(chemql.InvalidArgumentValue, match="empty species"):
        chemql.process_inline('reaction{"H2 + -> H2O"}')


def test_conditions_reports_unset_and_configured_values():
    chemql.reaction_state.update({
        "temperature_k": None,
        "pressure_pa": None,
        "catalysts": [],
    })
    unset = chemql.execute(["conditions"])
    assert "Temperature: Not Set" in unset
    assert "Pressure: Not Set" in unset
    assert "Catalysts: Not Set" in unset

    chemql.execute(["set", "temperature", "0C"])
    chemql.execute(["set", "pressure", "1bar"])
    chemql.execute(["set", "catalysts", "iron"])
    configured = chemql.execute(["conditions"])
    assert "Temperature: 273.15 K" in configured
    assert "Pressure: 100000 Pa" in configured
    assert "Catalysts: iron" in configured


def test_condition_terms_are_highlighted():
    get_line = chemql.ChemqlLexer().lex_document(
        Document("set temperature 723K pressure catalyst catalysts conditions")
    )
    tokens = get_line(0)

    assert ("class:condition", "temperature") in tokens
    assert ("class:condition", "pressure") in tokens
    assert ("class:condition", "catalyst") in tokens
    assert ("class:condition", "catalysts") in tokens
    assert ("class:command", "conditions") in tokens


def test_measurement_uncertainty_operator_is_highlighted():
    get_line = chemql.ChemqlLexer().lex_document(
        Document("let mass = 10.42 ± 0.03 g")
    )
    assert ("class:operator", "±") in get_line(0)

    get_line = chemql.ChemqlLexer().lex_document(
        Document("let mass = 10.42 +/- 0.03 g")
    )
    assert ("class:operator", "+/-") in get_line(0)


def test_interpolation_reuses_chemql_styles_and_adds_italics():
    get_line = chemql.ChemqlLexer().lex_document(
        Document("{{ search elements name like \"oxygen\" }}")
    )
    tokens = get_line(0)

    assert ("class:interpolation", "{{") in tokens
    assert ("class:command class:interpolation", "search") in tokens
    assert ("class:source class:interpolation", "elements") in tokens
    assert ("class:key class:interpolation", "name") in tokens
    assert ("class:operator class:interpolation", "like") in tokens
    assert ("class:string class:interpolation", '"oxygen"') in tokens
    assert ("class:interpolation", "}}") in tokens


def test_condition_commands_are_completed_contextually():
    completer = chemql.ChemqlCompleter()

    assert {item.text for item in completer.get_completions(Document("set "), None)} == {
        "temperature", "pressure", "catalysts"
    }
    assert {item.text for item in completer.get_completions(Document("set temperature "), None)} >= {
        "standard", "room", "0C", "0F", "0K"
    }
    assert {item.text for item in completer.get_completions(Document("set pressure "), None)} >= {
        "standard", "room", "0Pa", "0N/m^2", "0Nm^-2", "0bar"
    }
    assert [item.text for item in completer.get_completions(Document("add "), None)] == [
        "catalyst"
    ]
    assert "conditions" in {
        item.text for item in completer.get_completions(Document("cond"), None)
    }