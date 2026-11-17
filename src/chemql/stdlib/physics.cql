// physics — Physics formulas in SI units: motion, energy, waves, light, electricity, and orbits. (ChemQL standard library)

[[[
_PH_C = 299792458.0

_PH_H = 6.62607015e-34

_PH_G = 6.67430e-11

_PH_GRAVITY = 9.80665

def _ph_positive(value, name):
    if value <= 0:
        raise ValueError(name + " must be greater than zero.")
    return value

def _ph_velocity_after(initial_velocity, acceleration, time):
    """Final velocity v = v0 + a t."""
    return initial_velocity + acceleration * time

def _ph_distance_traveled(initial_velocity, acceleration, time):
    """Distance s = v0 t + a t^2 / 2."""
    return initial_velocity * time + 0.5 * acceleration * time * time

def _ph_kinetic_energy(mass, velocity):
    """Kinetic energy 1/2 m v^2 in joules."""
    return 0.5 * mass * velocity * velocity

def _ph_potential_energy(mass, height, gravity=9.80665):
    """Gravitational potential energy m g h in joules."""
    return mass * gravity * height

def _ph_momentum(mass, velocity):
    """Momentum m v."""
    return mass * velocity

def _ph_force(mass, acceleration):
    """Force F = m a in newtons."""
    return mass * acceleration

def _ph_work(applied_force, distance, angle_degrees=0.0):
    """Work done by a force over a distance at an angle (degrees)."""
    import math
    return applied_force * distance * math.cos(math.radians(angle_degrees))

def _ph_power(energy_joules, time):
    """Power = work / time in watts."""
    return energy_joules / _ph_positive(time, "time")

def _ph_gravitational_force(mass_one, mass_two, distance):
    """Newton's law of gravitation in newtons."""
    return _PH_G * mass_one * mass_two / _ph_positive(distance, "distance") ** 2

def _ph_escape_velocity(mass, radius):
    """Escape velocity from a body of given mass (kg) and radius (m)."""
    return (2 * _PH_G * _ph_positive(mass, "mass") / _ph_positive(radius, "radius")) ** 0.5

def _ph_orbital_period(central_mass, orbit_radius):
    """Period (s) of a circular orbit around a mass."""
    import math
    return 2 * math.pi * (_ph_positive(orbit_radius, "orbit_radius") ** 3 / (_PH_G * _ph_positive(central_mass, "central_mass"))) ** 0.5

def _ph_projectile_range(speed, angle_degrees, gravity=9.80665):
    """Horizontal range on level ground (no air resistance)."""
    import math
    return speed * speed * math.sin(2 * math.radians(angle_degrees)) / gravity

def _ph_projectile_max_height(speed, angle_degrees, gravity=9.80665):
    """Peak height reached (no air resistance)."""
    import math
    return (speed * math.sin(math.radians(angle_degrees))) ** 2 / (2 * gravity)

def _ph_projectile_flight_time(speed, angle_degrees, gravity=9.80665):
    """Time in the air on level ground (no air resistance)."""
    import math
    return 2 * speed * math.sin(math.radians(angle_degrees)) / gravity

def _ph_free_fall_time(height, gravity=9.80665):
    """Time to fall from rest through a height."""
    return (2 * _ph_positive(height, "height") / gravity) ** 0.5

def _ph_pendulum_period(length, gravity=9.80665):
    """Period of a simple pendulum for small swings."""
    import math
    return 2 * math.pi * (_ph_positive(length, "length") / gravity) ** 0.5

def _ph_spring_energy(spring_constant, stretch):
    """Energy stored in a spring, 1/2 k x^2."""
    return 0.5 * spring_constant * stretch * stretch

def _ph_wave_speed(frequency, wavelength):
    """Wave speed = frequency x wavelength."""
    return frequency * wavelength

def _ph_frequency_from_wavelength(wavelength):
    """Frequency (Hz) of light with the given wavelength (m)."""
    return _PH_C / _ph_positive(wavelength, "wavelength")

def _ph_wavelength_from_frequency(frequency):
    """Wavelength (m) of light with the given frequency (Hz)."""
    return _PH_C / _ph_positive(frequency, "frequency")

def _ph_photon_energy(frequency):
    """Photon energy E = h f in joules."""
    return _PH_H * frequency

def _ph_photon_energy_from_wavelength(wavelength):
    """Photon energy E = h c / wavelength in joules."""
    return _PH_H * _PH_C / _ph_positive(wavelength, "wavelength")

def _ph_de_broglie_wavelength(mass, velocity):
    """de Broglie wavelength h / (m v) in metres."""
    return _PH_H / (_ph_positive(mass, "mass") * _ph_positive(abs(velocity), "velocity"))

def _ph_rydberg_wavelength(lower_level, upper_level, charge=1):
    """Wavelength (m) of a hydrogen-like transition between two energy levels."""
    if not 1 <= lower_level < upper_level:
        raise ValueError("Need 1 <= lower_level < upper_level.")
    rydberg = 10973731.568160
    return 1 / (rydberg * charge ** 2 * (1 / lower_level ** 2 - 1 / upper_level ** 2))

def _ph_ohms_law_voltage(current, resistance):
    """Voltage V = I R."""
    return current * resistance

def _ph_electric_power(voltage, current):
    """Electric power P = V I in watts."""
    return voltage * current

def _ph_resistors_series(*resistances):
    """Total resistance of resistors in series."""
    if not resistances:
        raise ValueError("Give at least one resistance.")
    return sum(resistances)

def _ph_resistors_parallel(*resistances):
    """Total resistance of resistors in parallel."""
    if not resistances or any(r <= 0 for r in resistances):
        raise ValueError("Give one or more positive resistances.")
    return 1.0 / sum(1.0 / r for r in resistances)

def _ph_doppler_frequency(source_frequency, source_speed, observer_speed=0.0, medium_speed=343.0):
    """Observed frequency; positive speeds mean source and observer move toward each other."""
    return source_frequency * (medium_speed + observer_speed) / (medium_speed - source_speed)

def _ph_mass_energy(mass):
    """Rest energy E = m c^2 in joules."""
    return mass * _PH_C ** 2
]]]

public func velocity_after{initial_velocity, acceleration, time}
    return _ph_velocity_after(initial_velocity, acceleration, time)
endfunc

public func distance_traveled{initial_velocity, acceleration, time}
    return _ph_distance_traveled(initial_velocity, acceleration, time)
endfunc

public func kinetic_energy{mass, velocity}
    return _ph_kinetic_energy(mass, velocity)
endfunc

public func potential_energy{mass, height, gravity=9.80665}
    return _ph_potential_energy(mass, height, gravity)
endfunc

public func momentum{mass, velocity}
    return _ph_momentum(mass, velocity)
endfunc

public func force{mass, acceleration}
    return _ph_force(mass, acceleration)
endfunc

public func work{applied_force, distance, angle_degrees=0.0}
    return _ph_work(applied_force, distance, angle_degrees)
endfunc

public func power{energy_joules, time}
    return _ph_power(energy_joules, time)
endfunc

public func gravitational_force{mass_one, mass_two, distance}
    return _ph_gravitational_force(mass_one, mass_two, distance)
endfunc

public func escape_velocity{mass, radius}
    return _ph_escape_velocity(mass, radius)
endfunc

public func orbital_period{central_mass, orbit_radius}
    return _ph_orbital_period(central_mass, orbit_radius)
endfunc

public func projectile_range{speed, angle_degrees, gravity=9.80665}
    return _ph_projectile_range(speed, angle_degrees, gravity)
endfunc

public func projectile_max_height{speed, angle_degrees, gravity=9.80665}
    return _ph_projectile_max_height(speed, angle_degrees, gravity)
endfunc

public func projectile_flight_time{speed, angle_degrees, gravity=9.80665}
    return _ph_projectile_flight_time(speed, angle_degrees, gravity)
endfunc

public func free_fall_time{height, gravity=9.80665}
    return _ph_free_fall_time(height, gravity)
endfunc

public func pendulum_period{length, gravity=9.80665}
    return _ph_pendulum_period(length, gravity)
endfunc

public func spring_energy{spring_constant, stretch}
    return _ph_spring_energy(spring_constant, stretch)
endfunc

public func wave_speed{frequency, wavelength}
    return _ph_wave_speed(frequency, wavelength)
endfunc

public func frequency_from_wavelength{wavelength}
    return _ph_frequency_from_wavelength(wavelength)
endfunc

public func wavelength_from_frequency{frequency}
    return _ph_wavelength_from_frequency(frequency)
endfunc

public func photon_energy{frequency}
    return _ph_photon_energy(frequency)
endfunc

public func photon_energy_from_wavelength{wavelength}
    return _ph_photon_energy_from_wavelength(wavelength)
endfunc

public func de_broglie_wavelength{mass, velocity}
    return _ph_de_broglie_wavelength(mass, velocity)
endfunc

public func rydberg_wavelength{lower_level, upper_level, charge=1}
    return _ph_rydberg_wavelength(lower_level, upper_level, charge)
endfunc

public func ohms_law_voltage{current, resistance}
    return _ph_ohms_law_voltage(current, resistance)
endfunc

public func electric_power{voltage, current}
    return _ph_electric_power(voltage, current)
endfunc

public func resistors_series
    return _ph_resistors_series(*arguments)
endfunc

public func resistors_parallel
    return _ph_resistors_parallel(*arguments)
endfunc

public func doppler_frequency{source_frequency, source_speed, observer_speed=0.0, medium_speed=343.0}
    return _ph_doppler_frequency(source_frequency, source_speed, observer_speed, medium_speed)
endfunc

public func mass_energy{mass}
    return _ph_mass_energy(mass)
endfunc
