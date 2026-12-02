"""`codecql` command line: option handling and the fallback when Textual is missing."""
import sys

import pytest

from chemql import codecql


def test_parser_accepts_several_files_and_flags():
    arguments = codecql.build_parser().parse_args(["a.cql", "b.py", "--light", "--classic"])
    assert arguments.files == ["a.cql", "b.py"] and arguments.light and arguments.classic
    assert codecql.build_parser().parse_args([]).files == []


def test_missing_textual_falls_back_to_the_basic_editor(monkeypatch, capsys):
    launched = {}

    class FakeEditor:
        def __init__(self, filename):
            launched["filename"] = filename

        def run(self):
            launched["ran"] = True

    from chemql import codecql_legacy
    monkeypatch.setattr(codecql_legacy, "Editor", FakeEditor)
    monkeypatch.setitem(sys.modules, "textual", None)           # makes `import textual` fail
    monkeypatch.delitem(sys.modules, "chemql.codecql_tui", raising=False)
    codecql.main(["script.cql"])
    assert launched == {"filename": "script.cql", "ran": True}
    assert "Textual" in capsys.readouterr().err


def test_classic_flag_uses_the_basic_editor(monkeypatch):
    launched = {}

    class FakeEditor:
        def __init__(self, filename):
            launched["filename"] = filename

        def run(self):
            launched["ran"] = True

    from chemql import codecql_legacy
    monkeypatch.setattr(codecql_legacy, "Editor", FakeEditor)
    codecql.main(["--classic", "x.cql"])
    assert launched == {"filename": "x.cql", "ran": True}


def test_basic_editor_needs_a_file_name(monkeypatch):
    monkeypatch.setitem(sys.modules, "textual", None)
    monkeypatch.delitem(sys.modules, "chemql.codecql_tui", raising=False)
    with pytest.raises(SystemExit):
        codecql.main([])


def test_highlighting_flags_conflict():
    with pytest.raises(SystemExit):
        codecql.main(["--main-highlighting", "--local-highlighting"])


def test_editor_attribute_loads_the_classic_editor_lazily():
    assert codecql.Editor.__name__ == "Editor"
    with pytest.raises(AttributeError):
        codecql.not_a_thing
