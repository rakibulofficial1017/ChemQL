// chem::formula — Parse chemical formulas, compute masses, and balance equations. (ChemQL standard library)

[[[
_CF_SYMBOLS = ("H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr "
               "Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu "
               "Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg "
               "Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og").split()

_CF_WEIGHTS = [1.008, 4.0026, 6.94, 9.0122, 10.81, 12.011, 14.007, 15.999, 18.998, 20.180, 22.990, 24.305, 26.982,
               28.085, 30.974, 32.06, 35.45, 39.948, 39.098, 40.078, 44.956, 47.867, 50.942, 51.996, 54.938, 55.845,
               58.933, 58.693, 63.546, 65.38, 69.723, 72.630, 74.922, 78.971, 79.904, 83.798, 85.468, 87.62, 88.906,
               91.224, 92.906, 95.95, 98.0, 101.07, 102.91, 106.42, 107.87, 112.41, 114.82, 118.71, 121.76, 127.60,
               126.90, 131.29, 132.91, 137.33, 138.91, 140.12, 140.91, 144.24, 145.0, 150.36, 151.96, 157.25, 158.93,
               162.50, 164.93, 167.26, 168.93, 173.05, 174.97, 178.49, 180.95, 183.84, 186.21, 190.23, 192.22, 195.08,
               196.97, 200.59, 204.38, 207.2, 208.98, 209.0, 210.0, 222.0, 223.0, 226.0, 227.0, 232.04, 231.04, 238.03,
               237.0, 244.0, 243.0, 247.0, 247.0, 251.0, 252.0, 257.0, 258.0, 259.0, 266.0, 267.0, 268.0, 269.0, 270.0,
               277.0, 278.0, 281.0, 282.0, 285.0, 286.0, 289.0, 290.0, 293.0, 294.0, 294.0]

_CF_MASS = dict(zip(_CF_SYMBOLS, _CF_WEIGHTS))

def _cf_text(value, name="formula"):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(name + " must be non-empty text.")
    return value.strip()

def _cf_parse(formula):
    import re
    compact = _cf_text(formula).replace(" ", "")
    hydrate = re.split(r"[\u00b7.*]", compact)
    total = {}
    for part in hydrate:
        multiplier = 1
        match = re.match(r"^(\d+)(.*)$", part)
        if match and len(hydrate) > 1:
            multiplier, part = int(match.group(1)), match.group(2)
        if not part:
            raise ValueError("Invalid formula: " + compact)
        stack = [{}]
        i = 0
        while i < len(part):
            ch = part[i]
            if ch in "([{":
                stack.append({})
                i += 1
            elif ch in ")]}":
                if len(stack) < 2:
                    raise ValueError("Unbalanced brackets in formula: " + compact)
                digits = re.match(r"\d+", part[i + 1:])
                count = int(digits.group(0)) if digits else 1
                inner = stack.pop()
                for symbol, number in inner.items():
                    stack[-1][symbol] = stack[-1].get(symbol, 0) + number * count
                i += 1 + (len(digits.group(0)) if digits else 0)
            else:
                match = re.match(r"[A-Z][a-z]?", part[i:])
                if not match:
                    raise ValueError("Invalid formula: " + compact)
                symbol = match.group(0)
                if symbol not in _CF_MASS:
                    raise ValueError("Unknown element symbol: " + symbol)
                i += len(symbol)
                digits = re.match(r"\d+", part[i:])
                count = int(digits.group(0)) if digits else 1
                i += len(digits.group(0)) if digits else 0
                stack[-1][symbol] = stack[-1].get(symbol, 0) + count
        if len(stack) != 1:
            raise ValueError("Unbalanced brackets in formula: " + compact)
        for symbol, number in stack[0].items():
            total[symbol] = total.get(symbol, 0) + number * multiplier
    return total

def _cf_parse_formula(formula):
    """Count atoms per element, e.g. Ca(OH)2 gives {Ca: 1, O: 2, H: 2}."""
    return _cf_parse(formula)

def _cf_atomic_mass(symbol):
    """Standard atomic weight of an element symbol, in g/mol."""
    if symbol not in _CF_MASS:
        raise ValueError("Unknown element symbol: " + str(symbol))
    return _CF_MASS[symbol]

def _cf_atomic_number(symbol):
    """Atomic number of an element symbol."""
    if symbol not in _CF_MASS:
        raise ValueError("Unknown element symbol: " + str(symbol))
    return _CF_SYMBOLS.index(symbol) + 1

def _cf_symbol_from_number(number):
    """Element symbol for an atomic number (1-118)."""
    if int(number) != number or not 1 <= number <= 118:
        raise ValueError("Atomic number must be between 1 and 118.")
    return _CF_SYMBOLS[int(number) - 1]

def _cf_formula_mass(formula):
    """Molar mass of a formula in g/mol, e.g. CuSO4.5H2O."""
    return sum(_CF_MASS[symbol] * count for symbol, count in _cf_parse(formula).items())

def _cf_atom_total(formula):
    """Total number of atoms in one formula unit."""
    return sum(_cf_parse(formula).values())

def _cf_percent_composition(formula):
    """Mass percent of each element in a formula."""
    counts = _cf_parse(formula)
    total = sum(_CF_MASS[s] * c for s, c in counts.items())
    return {s: _CF_MASS[s] * c / total * 100.0 for s, c in counts.items()}

def _cf_hill_formula(formula):
    """Rewrite a formula in Hill order (C, H, then alphabetical)."""
    counts = _cf_parse(formula)
    if "C" in counts:
        order = ["C"] + (["H"] if "H" in counts else []) + sorted(s for s in counts if s not in ("C", "H"))
    else:
        order = sorted(counts)
    return "".join(s + (str(counts[s]) if counts[s] > 1 else "") for s in order)

def _cf_mass_to_moles(mass_g, formula):
    """Moles in a given mass (g) of a substance."""
    return mass_g / _cf_formula_mass(formula)

def _cf_moles_to_mass(moles, formula):
    """Mass (g) of a given number of moles."""
    return moles * _cf_formula_mass(formula)

def _cf_molecular_formula(empirical, molar_mass):
    """Molecular formula from an empirical formula and the measured molar mass."""
    unit = _cf_formula_mass(empirical)
    factor = round(molar_mass / unit)
    if factor < 1 or abs(factor * unit - molar_mass) > 0.05 * molar_mass:
        raise ValueError("Molar mass is not a whole multiple of the empirical formula mass.")
    counts = _cf_parse(empirical)
    return "".join(s + (str(c * factor) if c * factor > 1 else "") for s, c in counts.items())

def _cf_split_equation(equation):
    import re
    if not isinstance(equation, str):
        raise ValueError("equation must be text.")
    sides = re.split(r"\s*(?:->|=>|\u2192|=)\s*", equation.strip())
    if len(sides) != 2 or not sides[0] or not sides[1]:
        raise ValueError("Equation needs one arrow, e.g. H2 + O2 -> H2O.")
    return [[term.strip() for term in side.split("+") if term.strip()] for side in sides]

def _cf_split_coefficient(term):
    import re
    match = re.match(r"^(\d+)\s*(.+)$", term)
    return (int(match.group(1)), match.group(2).strip()) if match else (1, term)

def _cf_balance_equation(equation):
    """Balance a chemical equation, e.g. H2 + O2 -> H2O gives 2 H2 + O2 -> 2 H2O."""
    from fractions import Fraction
    from math import gcd
    left, right = _cf_split_equation(equation)
    species = [_cf_split_coefficient(t)[1] for t in left] + [_cf_split_coefficient(t)[1] for t in right]
    counts = [_cf_parse(s) for s in species]
    elements = sorted({e for c in counts for e in c})
    n = len(species)
    rows = [[Fraction((1 if j < len(left) else -1) * counts[j].get(e, 0)) for j in range(n)] for e in elements]
    pivots, row = [], 0
    for col in range(n):
        pivot = next((r for r in range(row, len(rows)) if rows[r][col] != 0), None)
        if pivot is None:
            continue
        rows[row], rows[pivot] = rows[pivot], rows[row]
        rows[row] = [x / rows[row][col] for x in rows[row]]
        for r in range(len(rows)):
            if r != row and rows[r][col] != 0:
                factor = rows[r][col]
                rows[r] = [x - factor * y for x, y in zip(rows[r], rows[row])]
        pivots.append(col)
        row += 1
    free = [c for c in range(n) if c not in pivots]
    if len(free) != 1:
        raise ValueError("Equation cannot be balanced uniquely.")
    solution = [Fraction(0)] * n
    solution[free[0]] = Fraction(1)
    for r, col in enumerate(pivots):
        solution[col] = -rows[r][free[0]]
    denominator = 1
    for value in solution:
        denominator = denominator * value.denominator // gcd(denominator, value.denominator)
    whole = [int(v * denominator) for v in solution]
    if any(v <= 0 for v in whole):
        raise ValueError("Equation cannot be balanced with positive coefficients.")
    divisor = 0
    for value in whole:
        divisor = gcd(divisor, value)
    whole = [v // divisor for v in whole]
    terms = [(str(c) + " " if c != 1 else "") + s for c, s in zip(whole, species)]
    return " + ".join(terms[:len(left)]) + " -> " + " + ".join(terms[len(left):])

def _cf_is_balanced(equation):
    """True if the atoms on both sides of an equation (with coefficients) match."""
    sides = _cf_split_equation(equation)
    totals = []
    for side in sides:
        total = {}
        for term in side:
            coefficient, species_formula = _cf_split_coefficient(term)
            for symbol, number in _cf_parse(species_formula).items():
                total[symbol] = total.get(symbol, 0) + number * coefficient
        totals.append(total)
    return totals[0] == totals[1]
]]]

public func parse_formula{formula}
    return _cf_parse_formula(formula)
endfunc

public func atomic_mass{symbol}
    return _cf_atomic_mass(symbol)
endfunc

public func atomic_number{symbol}
    return _cf_atomic_number(symbol)
endfunc

public func symbol_from_number{number}
    return _cf_symbol_from_number(number)
endfunc

public func formula_mass{formula}
    return _cf_formula_mass(formula)
endfunc

public func atom_total{formula}
    return _cf_atom_total(formula)
endfunc

public func percent_composition{formula}
    return _cf_percent_composition(formula)
endfunc

public func hill_formula{formula}
    return _cf_hill_formula(formula)
endfunc

public func mass_to_moles{mass_g, formula}
    return _cf_mass_to_moles(mass_g, formula)
endfunc

public func moles_to_mass{moles, formula}
    return _cf_moles_to_mass(moles, formula)
endfunc

public func molecular_formula{empirical, molar_mass}
    return _cf_molecular_formula(empirical, molar_mass)
endfunc

public func balance_equation{equation}
    return _cf_balance_equation(equation)
endfunc

public func is_balanced{equation}
    return _cf_is_balanced(equation)
endfunc
