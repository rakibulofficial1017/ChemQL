// diff — Compare texts: unified diffs, line and word changes, similarity.
// (ChemQL standard library)

[[[
import difflib

def _df_lines(text):
    if not isinstance(text, str):
        raise ValueError("Text must be a string.")
    return text.splitlines(keepends=True)

def _df_unified(old_text, new_text, old_name="a", new_name="b", context=3):
    old_lines = _df_lines(old_text)
    new_lines = _df_lines(new_text)
    diff_lines = difflib.unified_diff(
        old_lines, new_lines, fromfile=str(old_name), tofile=str(new_name), n=int(context)
    )
    return "".join(diff_lines)

def _df_line_changes(old_text, new_text):
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    blocks = []
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        name = {"equal": "equal", "replace": "replace", "delete": "delete", "insert": "insert"}[op]
        blocks.append({"op": name, "old": old_lines[i1:i2], "new": new_lines[j1:j2]})
    return blocks

def _df_summary(old_text, new_text):
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    added = removed = unchanged = 0
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            unchanged += i2 - i1
        elif op == "replace":
            removed += i2 - i1
            added += j2 - j1
        elif op == "delete":
            removed += i2 - i1
        elif op == "insert":
            added += j2 - j1
    return {"added": added, "removed": removed, "unchanged": unchanged}

def _df_word_changes(old_text, new_text):
    old_words = old_text.split()
    new_words = new_text.split()
    matcher = difflib.SequenceMatcher(a=old_words, b=new_words, autojunk=False)
    result = []
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            if old_words[i1:i2]:
                result.append(["equal", " ".join(old_words[i1:i2])])
        elif op == "replace":
            if old_words[i1:i2]:
                result.append(["delete", " ".join(old_words[i1:i2])])
            if new_words[j1:j2]:
                result.append(["insert", " ".join(new_words[j1:j2])])
        elif op == "delete":
            result.append(["delete", " ".join(old_words[i1:i2])])
        elif op == "insert":
            result.append(["insert", " ".join(new_words[j1:j2])])
    return result

def _df_similarity(old_text, new_text):
    matcher = difflib.SequenceMatcher(a=old_text, b=new_text, autojunk=False)
    return matcher.ratio()

def _df_is_identical(old_text, new_text):
    return old_text.splitlines() == new_text.splitlines()

def _df_close_matches(word, candidates, count=3, cutoff=0.6):
    return difflib.get_close_matches(word, list(candidates), n=int(count), cutoff=cutoff)
]]]

public func unified{old_text, new_text, old_name="a", new_name="b", context=3}
    return _df_unified(old_text, new_text, old_name, new_name, context)
endfunc

public func line_changes{old_text, new_text}
    return _df_line_changes(old_text, new_text)
endfunc

public func summary{old_text, new_text}
    return _df_summary(old_text, new_text)
endfunc

public func word_changes{old_text, new_text}
    return _df_word_changes(old_text, new_text)
endfunc

public func similarity{old_text, new_text}
    return _df_similarity(old_text, new_text)
endfunc

public func is_identical{old_text, new_text}
    return _df_is_identical(old_text, new_text)
endfunc

public func close_matches{word, candidates, count=3, cutoff=0.6}
    return _df_close_matches(word, candidates, count, cutoff)
endfunc
