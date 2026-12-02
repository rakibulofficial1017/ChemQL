// chem — Chemistry calculations: gases, pH, solutions, stoichiometry, thermodynamics, kinetics. (ChemQL standard library)

[[[
_C_R_ATM = 0.082057366080960  # L atm / (mol K)

_C_R = 8.314462618  # J / (mol K)

_C_AVOGADRO = 6.02214076e23

_C_FARADAY = 96485.33212

def _c_positive(value, name):
    if value <= 0:
        raise ValueError(name + " must be greater than zero.")
    return value

def _c_ideal_gas_pressure(moles, temperature_k, volume_l):
    """Pressure in atm from n (mol), T (K), V (L)."""
    return moles * _C_R_ATM * temperature_k / _c_positive(volume_l, "volume")

def _c_ideal_gas_volume(moles, temperature_k, pressure_atm):
    """Volume in litres from n (mol), T (K), P (atm)."""
    return moles * _C_R_ATM * temperature_k / _c_positive(pressure_atm, "pressure")

def _c_ideal_gas_moles(pressure_atm, volume_l, temperature_k):
    """Moles from P (atm), V (L), T (K)."""
    return pressure_atm * volume_l / (_C_R_ATM * _c_positive(temperature_k, "temperature"))

def _c_ideal_gas_temperature(pressure_atm, volume_l, moles):
    """Temperature in kelvin from P (atm), V (L), n (mol)."""
    return pressure_atm * volume_l / (_C_R_ATM * _c_positive(moles, "moles"))

def _c_combined_gas_law(p1, v1, t1, p2=None, v2=None, t2=None):
    """Solve P1 V1 / T1 = P2 V2 / T2 for the one value left out (None)."""
    values = [p1, v1, t1, p2, v2, t2]
    if sum(value is None for value in values) != 1:
        raise ValueError("Leave exactly one of p2, v2, t2 empty.")
    k = p1 * v1 / t1
    if p2 is None:
        return k * t2 / v2
    if v2 is None:
        return k * t2 / p2
    return p2 * v2 / k

def _c_ph(hydronium_molar):
    """pH from [H+] in mol/L."""
    import math
    return -math.log10(_c_positive(hydronium_molar, "concentration"))

def _c_poh(hydroxide_molar):
    """pOH from [OH-] in mol/L."""
    import math
    return -math.log10(_c_positive(hydroxide_molar, "concentration"))

def _c_h_from_ph(ph_value):
    """[H+] in mol/L from pH."""
    return 10.0 ** (-ph_value)

def _c_oh_from_ph(ph_value):
    """[OH-] in mol/L from pH at 25 C."""
    return 10.0 ** (ph_value - 14.0)

def _c_ph_weak_acid(concentration, ka):
    """pH of a weak acid solution (exact quadratic solution)."""
    import math
    _c_positive(concentration, "concentration")
    _c_positive(ka, "Ka")
    h = (-ka + math.sqrt(ka * ka + 4 * ka * concentration)) / 2
    return -math.log10(h)

def _c_ph_weak_base(concentration, kb):
    """pH of a weak base solution at 25 C (exact quadratic solution)."""
    import math
    _c_positive(concentration, "concentration")
    _c_positive(kb, "Kb")
    oh = (-kb + math.sqrt(kb * kb + 4 * kb * concentration)) / 2
    return 14.0 + math.log10(oh)

def _c_henderson_hasselbalch(pka, base_molar, acid_molar):
    """Buffer pH = pKa + log10([A-]/[HA])."""
    import math
    return pka + math.log10(_c_positive(base_molar, "base") / _c_positive(acid_molar, "acid"))

def _c_molarity(moles, volume_l):
    """Concentration in mol/L."""
    return moles / _c_positive(volume_l, "volume")

def _c_moles_from_molarity(concentration, volume_l):
    """Moles of solute from concentration (mol/L) and volume (L)."""
    return concentration * volume_l

def _c_dilution_volume(c1, c2, v2):
    """Stock volume V1 needed to make volume V2 at concentration C2 (C1 V1 = C2 V2)."""
    return c2 * v2 / _c_positive(c1, "stock concentration")

def _c_dilution_concentration(c1, v1, v2):
    """Final concentration C2 after diluting volume V1 at C1 to volume V2."""
    return c1 * v1 / _c_positive(v2, "final volume")

def _c_moles_from_mass(mass_g, molar_mass_g_mol):
    """Moles from mass (g) and molar mass (g/mol)."""
    return mass_g / _c_positive(molar_mass_g_mol, "molar mass")

def _c_mass_from_moles(moles, molar_mass_g_mol):
    """Mass (g) from moles and molar mass (g/mol)."""
    return moles * molar_mass_g_mol

def _c_particles_from_moles(moles):
    """Number of particles in a number of moles."""
    return moles * _C_AVOGADRO

def _c_moles_from_particles(particles):
    """Moles from a number of particles."""
    return particles / _C_AVOGADRO

def _c_percent_yield(actual, theoretical):
    """Percent yield = actual / theoretical * 100."""
    return actual / _c_positive(theoretical, "theoretical yield") * 100.0

def _c_percent_error(measured, accepted):
    """Percent error relative to an accepted value."""
    if accepted == 0:
        raise ValueError("Accepted value cannot be zero.")
    return abs(measured - accepted) / abs(accepted) * 100.0

def _c_density(mass, volume):
    """Density = mass / volume."""
    return mass / _c_positive(volume, "volume")

def _c_limiting_reagent(moles_a, coefficient_a, moles_b, coefficient_b):
    """Return 'a' or 'b' for the limiting reagent ('both' if exactly balanced)."""
    ratio_a = moles_a / _c_positive(coefficient_a, "coefficient")
    ratio_b = moles_b / _c_positive(coefficient_b, "coefficient")
    if abs(ratio_a - ratio_b) <= 1e-12 * max(abs(ratio_a), abs(ratio_b), 1.0):
        return "both"
    return "a" if ratio_a < ratio_b else "b"

def _c_heat_energy(mass_g, specific_heat, delta_t):
    """q = m c dT in joules (specific heat in J/(g K))."""
    return mass_g * specific_heat * delta_t

def _c_gibbs_free_energy(delta_h, temperature_k, delta_s):
    """Delta G = Delta H - T Delta S (consistent units, e.g. J/mol and J/(mol K))."""
    return delta_h - temperature_k * delta_s

def _c_equilibrium_constant(delta_g_j_mol, temperature_k=298.15):
    """K = exp(-Delta G / R T) with Delta G in J/mol."""
    import math
    return math.exp(-delta_g_j_mol / (_C_R * _c_positive(temperature_k, "temperature")))

def _c_nernst_potential(standard_potential, electrons, reaction_quotient, temperature_k=298.15):
    """Cell potential E = E0 - (R T / n F) ln Q, in volts."""
    import math
    _c_positive(electrons, "electrons")
    _c_positive(reaction_quotient, "reaction quotient")
    return standard_potential - (_C_R * temperature_k / (electrons * _C_FARADAY)) * math.log(reaction_quotient)

def _c_half_life_remaining(initial, half_life, elapsed):
    """Amount left after a time, given the half-life (same time units)."""
    return initial * 0.5 ** (elapsed / _c_positive(half_life, "half-life"))

def _c_half_life_from_rate(rate_constant):
    """Half-life of a first-order process, ln 2 / k."""
    import math
    return math.log(2) / _c_positive(rate_constant, "rate constant")

def _c_arrhenius_rate(pre_exponential, activation_energy_j_mol, temperature_k):
    """Rate constant k = A exp(-Ea / R T)."""
    import math
    return pre_exponential * math.exp(-activation_energy_j_mol / (_C_R * _c_positive(temperature_k, "temperature")))
]]]

public func ideal_gas_pressure{moles, temperature_k, volume_l}
    return _c_ideal_gas_pressure(moles, temperature_k, volume_l)
endfunc

public func ideal_gas_volume{moles, temperature_k, pressure_atm}
    return _c_ideal_gas_volume(moles, temperature_k, pressure_atm)
endfunc

public func ideal_gas_moles{pressure_atm, volume_l, temperature_k}
    return _c_ideal_gas_moles(pressure_atm, volume_l, temperature_k)
endfunc

public func ideal_gas_temperature{pressure_atm, volume_l, moles}
    return _c_ideal_gas_temperature(pressure_atm, volume_l, moles)
endfunc

public func combined_gas_law{p1, v1, t1, p2?, v2?, t2?}
    return _c_combined_gas_law(p1, v1, t1, p2, v2, t2)
endfunc

public func ph{hydronium_molar}
    return _c_ph(hydronium_molar)
endfunc

public func poh{hydroxide_molar}
    return _c_poh(hydroxide_molar)
endfunc

public func h_from_ph{ph_value}
    return _c_h_from_ph(ph_value)
endfunc

public func oh_from_ph{ph_value}
    return _c_oh_from_ph(ph_value)
endfunc

public func ph_weak_acid{concentration, ka}
    return _c_ph_weak_acid(concentration, ka)
endfunc

public func ph_weak_base{concentration, kb}
    return _c_ph_weak_base(concentration, kb)
endfunc

public func henderson_hasselbalch{pka, base_molar, acid_molar}
    return _c_henderson_hasselbalch(pka, base_molar, acid_molar)
endfunc

public func molarity{moles, volume_l}
    return _c_molarity(moles, volume_l)
endfunc

public func moles_from_molarity{concentration, volume_l}
    return _c_moles_from_molarity(concentration, volume_l)
endfunc

public func dilution_volume{c1, c2, v2}
    return _c_dilution_volume(c1, c2, v2)
endfunc

public func dilution_concentration{c1, v1, v2}
    return _c_dilution_concentration(c1, v1, v2)
endfunc

public func moles_from_mass{mass_g, molar_mass_g_mol}
    return _c_moles_from_mass(mass_g, molar_mass_g_mol)
endfunc

public func mass_from_moles{moles, molar_mass_g_mol}
    return _c_mass_from_moles(moles, molar_mass_g_mol)
endfunc

public func particles_from_moles{moles}
    return _c_particles_from_moles(moles)
endfunc

public func moles_from_particles{particles}
    return _c_moles_from_particles(particles)
endfunc

public func percent_yield{actual, theoretical}
    return _c_percent_yield(actual, theoretical)
endfunc

public func percent_error{measured, accepted}
    return _c_percent_error(measured, accepted)
endfunc

public func density{mass, volume}
    return _c_density(mass, volume)
endfunc

public func limiting_reagent{moles_a, coefficient_a, moles_b, coefficient_b}
    return _c_limiting_reagent(moles_a, coefficient_a, moles_b, coefficient_b)
endfunc

public func heat_energy{mass_g, specific_heat, delta_t}
    return _c_heat_energy(mass_g, specific_heat, delta_t)
endfunc

public func gibbs_free_energy{delta_h, temperature_k, delta_s}
    return _c_gibbs_free_energy(delta_h, temperature_k, delta_s)
endfunc

public func equilibrium_constant{delta_g_j_mol, temperature_k=298.15}
    return _c_equilibrium_constant(delta_g_j_mol, temperature_k)
endfunc

public func nernst_potential{standard_potential, electrons, reaction_quotient, temperature_k=298.15}
    return _c_nernst_potential(standard_potential, electrons, reaction_quotient, temperature_k)
endfunc

public func half_life_remaining{initial, half_life, elapsed}
    return _c_half_life_remaining(initial, half_life, elapsed)
endfunc

public func half_life_from_rate{rate_constant}
    return _c_half_life_from_rate(rate_constant)
endfunc

public func arrhenius_rate{pre_exponential, activation_energy_j_mol, temperature_k}
    return _c_arrhenius_rate(pre_exponential, activation_energy_j_mol, temperature_k)
endfunc
