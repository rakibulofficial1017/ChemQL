// ChemQL comprehensive language smoke test

// Variables and arithmetic
let answer = 40 + 2
answer
answer * 2
answer / 2
answer % 8
answer ** 2

// Strings, lists, dictionaries, and interpolation
let name = "ChemQL"
"Hello "name
[1, 2, 3, 4]
{"name": "water", "formula": "H2O"}

// Functions and lambdas
func greet{name}
    return "Hello "name
endfunc
greet{"Ada"}

func add{x, y}
    return x + y
endfunc
add{3, 4}

let double = fn{x -> x * 2}
double{9}
fn{a, b -> a + b}{10, 5}
fn{a -> fn{b -> a + b}}{1}{2}

// Preprocessor macros
define WHO "Ada"
@WHO
definitions
macros

// Searches and chemistry lookups
search elements symbol = "Fe" return name symbol number
search elements number > 10 and number < 20 limit 5 return name symbol
search molecules molecular_weight < 20 sort molecular_weight limit 5
findel "Fe"
findel Fe
findmol "Water"
molecule{"H2O"}
element{"Fe", "melt"}
molar_mass{"H2O"}
empirical_formula{"C6H12O6"}
count_atoms{"H2SO4", "O"}

// Stoichiometry and reaction prediction
balance H2 + O2 -> H2O
balance CH4 + O2 -> CO2 + H2O
reaction{"H2 + O2 -> H2O"}
predict CH4 O2
predict H2 Cl2
predict HCl NaOH
predict Zn + CuSO4
predict Na2CO3 + HCl
predict C2H4 + Br2

// Reaction conditions
set temperature 723.15K
set pressure 20.265MPa
set catalysts iron
conditions
react N2 + 3H2

// Units and uncertainty
let power = 3 W
let time = 4 s
power * time
let mass = 10.42 +/- 0.03 g
let volume = 25.0 +/- 0.1 mL
mass / volume
let density = quantity{1, "g/mL"}
to{quantity{12, "m"}, "cm"}
quantity{5, "m"}
uncertain{10.42, 0.03}
dimension{3 W}
unit_of{3 W}
magnitude{12 J, "kJ"}

// Symbolic algebra
algebra diff x: x^3 + 2*x
algebra integrate x from 0 to 3: x^2
algebra limit x to 0: sin(x)/x
algebra series x around 0 order 4: e^x
algebra apart x: (2x + 3)/(x^2 - 1)
algebra solve x^2 - 4 = 0
algebra factor x: x^3 - x
algebra gcd 12, 18
algebra factorint 360
sym_eval{"x^2 + 1", {"x": 3}}
sym_diff{"x^4", "x", 2}
sym_integrate{"x^2", "x", 0, 3}
sym_limit{"sin(x)/x", "x", 0}
sym_factor{"x^3 - x", "x"}

// Structs and inheritance
struct Animal
    name!
    sound!
endstruct

func Animal.speak{}
    return this.name + " says " + this.sound
endfunc

let dog = Animal{"Rex", "Woof"}
dog.speak{}
dog.name = "Buddy"
dog.speak{}

struct Dog from Animal
    breed!
endstruct

func Dog.speak{}
    return this.name + " (" + this.breed + ") barks"
endfunc

let d = Dog{"Rex", "Woof", "Labrador"}
d.speak{}

// Records and enums
record Point
    x
    y
endrecord

let p = Point{3, 4}
p.x
p.y

enum Color
    RED
    GREEN
    BLUE
endenum
Color.RED

// Namespaces
namespace mathlab
    public let pi = 3.14159
endnamespace
mathlab::pi

// Control flow
if 3 > 2
    100
else
    0
endif

for i in [1, 2, 3]
    i * i
endfor

let counter = 0
while counter < 3
    counter = counter + 1
endwhile
counter

// Standard-library packages
load fp
fp::map{double, [1, 2, 3, 4]}
fp::filter{fn{x -> x > 2}, [1, 2, 3, 4]}
fp::reduce{fn{a, b -> a + b}, [1, 2, 3, 4]}
load collections
collections::unique{[1, 2, 2, 3, 3, 3]}

load math
math::sqrt{16}
math::PI

load sequences
sequences::range_list{1, 6}

load sets
sets::union{[1, 2], [2, 3]}

load fractions
fractions::create{1, 8}

load quantities
quantities::density{10, 2}

load text
text::upper{"chemql"}
text::reverse{"stressed"}

load regex
regex::is_match{"^a.*z$", "abz"}

load json
json::dumps{{"a": 1, "b": 2}}

// Assertions
test "core arithmetic"
    assert answer == 42
    assert double{5} == 10
    assert add{2, 3} == 5
    assert counter == 3
endtest
