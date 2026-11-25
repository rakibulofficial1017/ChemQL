// quantities — Constants and calculations that use quantities with units
// (5 mol, 25 °C, 1 atm). (ChemQL standard library)

[[[
def _qt_num(value, unit=None):
    """Accept either a Quantity or a plain number; return the raw number in
    the given unit (or as-is for a plain number, which is assumed to already
    be in that unit)."""
    if isinstance(value, Quantity):
        return value.value_in(unit) if unit else value.value
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"Expected a number or a quantity with a unit, got {value!r}.")

def _qt_temperature_k(value):
    """Accept a Quantity in K, °C or °F, or a plain number (assumed Kelvin)."""
    if isinstance(value, Quantity):
        return value.value_in("K")
    return float(value)

def _qt_ideal_gas_pressure(moles, temperature, volume):
    n = _qt_num(moles, "mol")
    t = _qt_temperature_k(temperature)
    v = _qt_num(volume, "L")
    if v <= 0:
        raise ValueError("volume must be greater than zero.")
    pressure_kpa = n * R * t / v  # R in L*kPa/(mol*K)
    return Quantity(pressure_kpa, "kPa")

def _qt_ideal_gas_volume(moles, temperature, pressure):
    n = _qt_num(moles, "mol")
    t = _qt_temperature_k(temperature)
    p = _qt_num(pressure, "kPa")
    if p <= 0:
        raise ValueError("pressure must be greater than zero.")
    volume_l = n * R * t / p
    return Quantity(volume_l, "L")

def _qt_ideal_gas_moles(pressure, volume, temperature):
    p = _qt_num(pressure, "kPa")
    v = _qt_num(volume, "L")
    t = _qt_temperature_k(temperature)
    if t <= 0:
        raise ValueError("temperature must be greater than zero (in Kelvin).")
    moles = p * v / (R * t)
    return Quantity(moles, "mol")

def _qt_ideal_gas_temperature(pressure, volume, moles):
    p = _qt_num(pressure, "kPa")
    v = _qt_num(volume, "L")
    n = _qt_num(moles, "mol")
    if n <= 0:
        raise ValueError("moles must be greater than zero.")
    temperature_k = p * v / (R * n)
    return Quantity(temperature_k, "K")

def _qt_molarity(moles, volume):
    n = _qt_num(moles, "mol")
    v = _qt_num(volume, "L")
    if v <= 0:
        raise ValueError("volume must be greater than zero.")
    return Quantity(n / v, "mol/L")

def _qt_moles_from_mass(mass, molar_mass):
    m = _qt_num(mass, "g")
    mm = _qt_num(molar_mass, "g/mol")
    if mm <= 0:
        raise ValueError("molar_mass must be greater than zero.")
    return Quantity(m / mm, "mol")

def _qt_mass_from_moles(moles, molar_mass):
    n = _qt_num(moles, "mol")
    mm = _qt_num(molar_mass, "g/mol")
    return Quantity(n * mm, "g")

def _qt_dilution_volume(stock_concentration, target_concentration, target_volume):
    c1 = _qt_num(stock_concentration, "mol/L")
    c2 = _qt_num(target_concentration, "mol/L")
    v2 = _qt_num(target_volume, "mL")
    if c1 <= 0:
        raise ValueError("stock_concentration must be greater than zero.")
    return Quantity(c2 * v2 / c1, "mL")

def _qt_density(mass, volume):
    m = _qt_num(mass, "g")
    v = _qt_num(volume, "mL")
    if v <= 0:
        raise ValueError("volume must be greater than zero.")
    return Quantity(m / v, "g/mL")

def _qt_heat_energy(mass, specific_heat, temperature_change):
    m = _qt_num(mass, "g")
    c = _qt_num(specific_heat, "J/(g*K)")
    # A temperature CHANGE (delta) is the same size in K, °C or a scaled
    # difference in °F; only an absolute reading needs the zero-point shift
    # that .value_in("K") would apply, so a Quantity here is read via its
    # raw .value together with its declared unit's scale (not its offset).
    if isinstance(temperature_change, Quantity):
        unit_name = str(temperature_change.unit)
        if "°F" in unit_name or "degF" in unit_name:
            dt = temperature_change.value * 5 / 9
        else:
            dt = temperature_change.value
    else:
        dt = float(temperature_change)
    return Quantity(m * c * dt, "J")

def _qt_photon_energy(wavelength):
    wl = _qt_num(wavelength, "m")
    if wl <= 0:
        raise ValueError("wavelength must be greater than zero.")
    return Quantity(H_PLANCK * C_LIGHT / wl, "J")

def _qt_photon_wavelength(energy):
    e = _qt_num(energy, "J")
    if e <= 0:
        raise ValueError("energy must be greater than zero.")
    wavelength_m = H_PLANCK * C_LIGHT / e
    return Quantity(wavelength_m * 1e9, "nm")

def _qt_kinetic_energy(mass, speed):
    m = _qt_num(mass, "kg")
    v = _qt_num(speed, "m/s")
    return Quantity(0.5 * m * v * v, "J")

def _qt_half_life_remaining(initial, half_life, elapsed):
    n0 = _qt_num(initial)
    half_life_s = _qt_num(half_life, "s")
    elapsed_s = _qt_num(elapsed, "s")
    if half_life_s <= 0:
        raise ValueError("half_life must be greater than zero.")
    return n0 * (0.5 ** (elapsed_s / half_life_s))

def _qt_reaction_rate(concentration_change, time_change):
    dc = _qt_num(concentration_change, "mol/L")
    dt = _qt_num(time_change, "s")
    if dt == 0:
        raise ValueError("time_change must not be zero.")
    return Quantity(dc / dt, "mol/(L*s)")
]]]

public let R = 8.314462618
public let R_ATM = 0.08205736608096
public let N_A = 6.02214076e+23
public let K_B = 1.380649e-23
public let H_PLANCK = 6.62607015e-34
public let C_LIGHT = 299792458.0
public let FARADAY = 96485.33212
public let ELEMENTARY_CHARGE = 1.602176634e-19
public let STANDARD_GRAVITY = 9.80665
public let STANDARD_PRESSURE_KPA = 101.325
public let STANDARD_TEMPERATURE_K = 273.15
public let WATER_SPECIFIC_HEAT = 4.184

public func ideal_gas_pressure{moles, temperature, volume}
    return _qt_ideal_gas_pressure(moles, temperature, volume)
endfunc

public func ideal_gas_volume{moles, temperature, pressure}
    return _qt_ideal_gas_volume(moles, temperature, pressure)
endfunc

public func ideal_gas_moles{pressure, volume, temperature}
    return _qt_ideal_gas_moles(pressure, volume, temperature)
endfunc

public func ideal_gas_temperature{pressure, volume, moles}
    return _qt_ideal_gas_temperature(pressure, volume, moles)
endfunc

public func molarity{moles, volume}
    return _qt_molarity(moles, volume)
endfunc

public func moles_from_mass{mass, molar_mass}
    return _qt_moles_from_mass(mass, molar_mass)
endfunc

public func mass_from_moles{moles, molar_mass}
    return _qt_mass_from_moles(moles, molar_mass)
endfunc

public func dilution_volume{stock_concentration, target_concentration, target_volume}
    return _qt_dilution_volume(stock_concentration, target_concentration, target_volume)
endfunc

public func density{mass, volume}
    return _qt_density(mass, volume)
endfunc

public func heat_energy{mass, specific_heat, temperature_change}
    return _qt_heat_energy(mass, specific_heat, temperature_change)
endfunc

public func photon_energy{wavelength}
    return _qt_photon_energy(wavelength)
endfunc

public func photon_wavelength{energy}
    return _qt_photon_wavelength(energy)
endfunc

public func kinetic_energy{mass, speed}
    return _qt_kinetic_energy(mass, speed)
endfunc

public func half_life_remaining{initial, half_life, elapsed}
    return _qt_half_life_remaining(initial, half_life, elapsed)
endfunc

public func reaction_rate{concentration_change, time_change}
    return _qt_reaction_rate(concentration_change, time_change)
endfunc
