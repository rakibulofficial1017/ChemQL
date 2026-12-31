from types import SimpleNamespace

from chemql import codecql
from chemql import codecqlx


def test_console_executes_chemql_and_strips_ansi():
    executed = []
    fake_chemql = SimpleNamespace(
        NO_ANSI=False,
        process_lines=lambda lines: (executed.extend(lines), print("\033[31mresult\033[0m")),
    )

    stdout, stderr = codecqlx._execute_console_chemql(fake_chemql, "search elements")

    assert executed == ["search elements"]
    assert stdout == "result\n"
    assert stderr == ""
    assert fake_chemql.NO_ANSI is False


def test_console_reports_chemql_errors_without_ansi():
    def fail(_lines):
        raise ValueError("\033[31mbad input\033[0m")

    fake_chemql = SimpleNamespace(NO_ANSI=True, process_lines=fail)

    stdout, stderr = codecqlx._execute_console_chemql(fake_chemql, "bad")

    assert stdout == ""
    assert stderr == "Error: ValueError: bad input\n"


def test_repl_continuation_helper_accepts_parameterized_functions():
    assert codecql.multiline_input_needs_more("func greet{name, age?}")
    assert not codecql.multiline_input_needs_more(
        "func greet{name, age?}\n    return name\nendfunc"
    )
