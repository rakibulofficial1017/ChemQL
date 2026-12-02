// ciphers — Classic ciphers for puzzles and teaching (not secure). (ChemQL standard library)

[[[
_CI_MORSE = {"a": ".-", "b": "-...", "c": "-.-.", "d": "-..", "e": ".", "f": "..-.", "g": "--.", "h": "....",
             "i": "..", "j": ".---", "k": "-.-", "l": ".-..", "m": "--", "n": "-.", "o": "---", "p": ".--.",
             "q": "--.-", "r": ".-.", "s": "...", "t": "-", "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
             "y": "-.--", "z": "--..", "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-",
             "5": ".....", "6": "-....", "7": "--...", "8": "---..", "9": "----.", ".": ".-.-.-", ",": "--..--",
             "?": "..--..", "!": "-.-.--", "/": "-..-.", "-": "-....-", "'": ".----."}

def _ci_text(value, name="text"):
    if not isinstance(value, str):
        raise ValueError(name + " must be text.")
    return value

def _ci_shift_letters(text, shift):
    out = []
    for ch in _ci_text(text):
        if "a" <= ch <= "z":
            out.append(chr((ord(ch) - 97 + shift) % 26 + 97))
        elif "A" <= ch <= "Z":
            out.append(chr((ord(ch) - 65 + shift) % 26 + 65))
        else:
            out.append(ch)
    return "".join(out)

def _ci_caesar(text, shift):
    """Shift every letter forward by `shift` places."""
    if int(shift) != shift:
        raise ValueError("shift must be an integer.")
    return _ci_shift_letters(text, int(shift))

def _ci_caesar_decode(text, shift):
    """Undo a Caesar shift."""
    if int(shift) != shift:
        raise ValueError("shift must be an integer.")
    return _ci_shift_letters(text, -int(shift))

def _ci_rot13(text):
    """ROT13 (applying it twice gives the original)."""
    return _ci_shift_letters(text, 13)

def _ci_atbash(text):
    """Swap each letter with its mirror (a-z, b-y, ...)."""
    out = []
    for ch in _ci_text(text):
        if "a" <= ch <= "z":
            out.append(chr(219 - ord(ch)))
        elif "A" <= ch <= "Z":
            out.append(chr(155 - ord(ch)))
        else:
            out.append(ch)
    return "".join(out)

def _ci_vigenere_shift(text, key, direction):
    letters = [ord(c.lower()) - 97 for c in _ci_text(key, "key") if c.isalpha() and c.isascii()]
    if not letters:
        raise ValueError("key must contain at least one letter.")
    out, index = [], 0
    for ch in _ci_text(text):
        if ch.isascii() and ch.isalpha():
            base = 97 if ch.islower() else 65
            out.append(chr((ord(ch) - base + direction * letters[index % len(letters)]) % 26 + base))
            index += 1
        else:
            out.append(ch)
    return "".join(out)

def _ci_vigenere(text, key):
    """Encrypt with a repeating keyword."""
    return _ci_vigenere_shift(text, key, 1)

def _ci_vigenere_decode(text, key):
    """Decrypt text made with vigenere."""
    return _ci_vigenere_shift(text, key, -1)

def _ci_morse_encode(text):
    """Text to Morse code (letters separated by spaces, words by ' / ')."""
    words = []
    for word in _ci_text(text).casefold().split():
        try:
            words.append(" ".join(_CI_MORSE[c] for c in word))
        except KeyError as exc:
            raise ValueError("Cannot encode character " + repr(exc.args[0]) + " in Morse.") from exc
    return " / ".join(words)

def _ci_morse_decode(text):
    """Morse code back to text."""
    reverse = {v: k for k, v in _CI_MORSE.items()}
    words = []
    for word in _ci_text(text).strip().split("/"):
        try:
            words.append("".join(reverse[code] for code in word.split()))
        except KeyError as exc:
            raise ValueError("Unknown Morse code " + repr(exc.args[0]) + ".") from exc
    return " ".join(words)

def _ci_rail_fence(text, rails):
    """Zig-zag transposition cipher with the given number of rails."""
    message, rails = _ci_text(text), int(rails)
    if rails < 2:
        raise ValueError("rails must be at least 2.")
    rows, row, step = [[] for _ in range(rails)], 0, 1
    for ch in message:
        rows[row].append(ch)
        if row == 0:
            step = 1
        elif row == rails - 1:
            step = -1
        row += step
    return "".join("".join(r) for r in rows)

def _ci_rail_fence_decode(text, rails):
    """Undo rail_fence."""
    message, rails = _ci_text(text), int(rails)
    if rails < 2:
        raise ValueError("rails must be at least 2.")
    pattern, row, step = [], 0, 1
    for _ in message:
        pattern.append(row)
        if row == 0:
            step = 1
        elif row == rails - 1:
            step = -1
        row += step
    positions = sorted(range(len(message)), key=lambda i: (pattern[i], i))
    out = [""] * len(message)
    for char, position in zip(message, positions):
        out[position] = char
    return "".join(out)
]]]

public func caesar{text, shift}
    return _ci_caesar(text, shift)
endfunc

public func caesar_decode{text, shift}
    return _ci_caesar_decode(text, shift)
endfunc

public func rot13{text}
    return _ci_rot13(text)
endfunc

public func atbash{text}
    return _ci_atbash(text)
endfunc

public func vigenere{text, key}
    return _ci_vigenere(text, key)
endfunc

public func vigenere_decode{text, key}
    return _ci_vigenere_decode(text, key)
endfunc

public func morse_encode{text}
    return _ci_morse_encode(text)
endfunc

public func morse_decode{text}
    return _ci_morse_decode(text)
endfunc

public func rail_fence{text, rails}
    return _ci_rail_fence(text, rails)
endfunc

public func rail_fence_decode{text, rails}
    return _ci_rail_fence_decode(text, rails)
endfunc
