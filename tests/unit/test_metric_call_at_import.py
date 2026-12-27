from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest
from support import diff_context, metric_context, modified

from tingle.mills.metrics.import_calls import call_at_import, call_at_import_diff
from tingle.mills.metrics.import_calls import validate_params as validate_import_params

if TYPE_CHECKING:
    from tingle.pacts.metrics import MetricResult

CLOCK = {"callees": ["now", "today", "utcnow", "time.time"]}


def _run(code: str, **params: object) -> MetricResult:
    return call_at_import(metric_context({"test_it.py": code}, {**CLOCK, **params}))


@pytest.mark.parametrize(
    ("code", "expected"),
    (
        pytest.param("STARTED = datetime.now()\n", 1, id="module-level"),
        pytest.param("X = datetime.datetime.now()\n", 1, id="longer-dotted-name"),
        pytest.param("X = now()\n", 1, id="bare-name"),
        pytest.param("class A:\n    started = datetime.now()\n", 1, id="class-body"),
        pytest.param(
            "CONFIG = make(\n    started=datetime.now(),\n)\n",
            1,
            id="continuation-line",
        ),
        pytest.param("@cache(at=time.time())\ndef f(): pass\n", 1, id="decorator"),
        pytest.param(
            "class A:\n    @cache(at=time.time())\n    def f(self): pass\n",
            1,
            id="method-decorator",
        ),
        pytest.param("def f(at=datetime.now()): pass\n", 1, id="default"),
        pytest.param("def f(*, at=datetime.now()): pass\n", 1, id="keyword-default"),
        pytest.param(
            "class A:\n    def f(self, at=datetime.now()): pass\n",
            1,
            id="method-default",
        ),
        pytest.param("f = lambda at=datetime.now(): at\n", 1, id="lambda-default"),
        pytest.param("if FLAG:\n    S = datetime.now()\n", 1, id="module-level-if"),
        pytest.param("A = datetime.now(); B = time.time()\n", 2, id="two-on-a-line"),
        pytest.param(
            "X = {'a': datetime.now(), 'b': lambda: time.time()}\n",
            1,
            id="eager-beside-lambda",
        ),
        pytest.param("X = datetime.now().time()\n", 1, id="chained-on-a-clock-read"),
        pytest.param("def f():\n    return datetime.now()\n", 0, id="function-body"),
        pytest.param(
            "async def f():\n    return datetime.now()\n", 0, id="async-function-body"
        ),
        pytest.param("def f(): return datetime.now()\n", 0, id="one-line-def"),
        pytest.param("f = lambda: datetime.now()\n", 0, id="lambda-body"),
        pytest.param(
            "class A:\n    def f(self):\n        return time.time()\n",
            0,
            id="method-body",
        ),
        pytest.param('X = "datetime.now()"\n', 0, id="string"),
        pytest.param("f = lambda s='now()': s\n", 0, id="string-default"),
        pytest.param("def now(): pass\n", 0, id="function-named-like-the-callee"),
        pytest.param("X = datetime.time(12)\n", 0, id="other-dotted-name"),
        pytest.param("X = time()\n", 0, id="dotted-callee-called-bare"),
        pytest.param("from time import time\nT = time()\n", 1, id="from-import"),
        pytest.param(
            "from time import time as clock\nT = clock()\n", 1, id="from-import-alias"
        ),
        pytest.param("import time as t\nU = t.time()\n", 1, id="module-alias"),
        pytest.param(
            "from x.time import time\nT = time()\n", 1, id="from-import-prefixed"
        ),
        pytest.param(
            "from x import now as current\nT = current()\n", 1, id="bare-callee-alias"
        ),
        pytest.param(
            "import foo as time\nT = time.time()\n",
            1,
            id="module-alias-named-as-callee",
        ),
        pytest.param(
            "from x import foo as now\nT = now()\n", 1, id="from-alias-named-as-callee"
        ),
        pytest.param("import time\nV = time.time()\n", 1, id="plain-import"),
        pytest.param("W = clock.time.time()\n", 1, id="unbound-prefix"),
        pytest.param("X = get().time.time()\n", 1, id="prefix-is-a-call"),
        pytest.param(
            "import time as t\nX = get().t.time()\n", 0, id="alias-not-at-the-root"
        ),
        pytest.param(
            "import time as t\nX = t.time.sleep()\n", 0, id="callee-is-a-prefix"
        ),
        pytest.param("from time import time\nT = time\n", 0, id="reference-is-no-call"),
        pytest.param(
            "from datetime import time\nZ = time(12)\n", 0, id="other-from-import"
        ),
        pytest.param(
            "from os import *\nfrom datetime import time\nZ = time(12)\n",
            0,
            id="star-import-adds-no-bare-match",
        ),
        pytest.param(
            "from os import *\nfrom time import time\nT = time()\n",
            1,
            id="star-import-keeps-other-imports",
        ),
        pytest.param("from .time import time\nA = time()\n", 0, id="relative-import"),
        pytest.param(
            "from . import time as t\nA = t.time()\n", 0, id="relative-module-alias"
        ),
        pytest.param(
            "if __name__ == '__main__':\n    main(time.time())\n", 0, id="main-guard"
        ),
        pytest.param(
            'if __name__ == "__main__":\n    pass\nelse:\n    S = time.time()\n',
            1,
            id="main-guard-else",
        ),
        pytest.param(
            "if '__main__' == __name__:\n    main(time.time())\n",
            0,
            id="main-guard-reversed",
        ),
        pytest.param(
            "if __name__ == '__main__' and DEBUG:\n    S = time.time()\n",
            1,
            id="main-guard-with-more",
        ),
        pytest.param("G = (now() for _ in range(3))\n", 0, id="lazy-generator"),
        pytest.param(
            "G = (x for x in make(now()))\n", 1, id="generator-first-iterable"
        ),
        pytest.param("G = [now() for _ in range(3)]\n", 1, id="list-comprehension"),
        pytest.param("stamp: now() = 1\n", 0, id="annotation"),
        pytest.param("class A:\n    stamp: now()\n", 0, id="class-annotation"),
        pytest.param("stamp: int = now()\n", 1, id="annotated-value"),
        pytest.param(
            "from __future__ import annotations\nstamp: now() = 1\n",
            0,
            id="postponed-annotation",
        ),
    ),
)
def test_counts_the_calls_that_run_at_import(code: str, expected: int) -> None:
    assert _run(code).value == expected


@pytest.mark.skipif(sys.version_info < (3, 12), reason="needs type parameter syntax")
@pytest.mark.parametrize(
    ("code", "expected"),
    (
        pytest.param("type S = list[now()]\n", 0, id="type-alias-value"),
        pytest.param("class D[T: now()]: pass\n", 0, id="class-bound"),
        pytest.param("class D[T: (now(), int)]: pass\n", 0, id="class-constraints"),
        pytest.param("def f[T: now()](): pass\n", 0, id="function-bound"),
        pytest.param("type S[T: now()] = list[T]\n", 0, id="type-alias-bound"),
        pytest.param("class D[T](make(now())): pass\n", 1, id="class-base"),
        pytest.param("@cache(now())\nclass D[T]: pass\n", 1, id="class-decorator"),
        pytest.param("class D[T]:\n    S = now()\n", 1, id="generic-class-body"),
    ),
)
def test_type_parameters_and_aliases_do_not_run_at_import(
    code: str, expected: int
) -> None:
    assert _run(code).value == expected


def test_a_call_counts_at_the_line_it_starts_on() -> None:
    result = _run("X = 1\nY = make(\n    datetime.now(\n        tz,\n    )\n)\n")

    assert [str(o) for o in result.occurrences] == ["test_it.py:3"]


def test_an_expression_a_thousand_levels_deep_is_walked() -> None:
    code = "X = " + " + ".join(["1"] * 1200) + " + now()\n"

    assert _run(code).value == 1


def test_ignore_lines_excuses_a_call() -> None:
    code = "A = datetime.now()  # legacy\nB = datetime.now()\n"

    assert _run(code, ignore_lines=["legacy"]).value == 1


def test_only_python_files_are_read() -> None:
    result = call_at_import(metric_context({"notes.txt": "X = now()\n"}, CLOCK))

    assert result.value == 0


def test_syntax_error_skips_the_file_with_a_warning() -> None:
    result = _run("X = datetime.now(\n")

    assert result.value == 0
    assert "syntax error" in result.warnings[0]


def test_a_file_that_names_no_callee_is_not_parsed() -> None:
    result = _run("def broken(:\n")

    assert result.value == 0
    assert not result.warnings


def test_diff_counts_a_second_call_on_a_line_that_already_has_one() -> None:
    base = "A = datetime.now()\n"
    current = "A = datetime.now(); B = time.time()\n"
    file = modified("test_it.py", added=frozenset({1}), removed=frozenset({1}))

    result = call_at_import_diff(
        diff_context(
            {"test_it.py": current},
            files=(file,),
            base={"test_it.py": base},
            params=CLOCK,
        )
    )

    assert (result.added, result.removed, result.net) == (2, 1, 1)


def test_diff_ignores_a_call_the_branch_did_not_touch() -> None:
    code = "A = 1\nB = datetime.now()\n"
    file = modified("test_it.py", added=frozenset({1}))

    result = call_at_import_diff(
        diff_context(
            {"test_it.py": code}, files=(file,), base={"test_it.py": code}, params=CLOCK
        )
    )

    assert result.net == 0


def test_validate_params() -> None:
    assert not validate_import_params(CLOCK)
    assert not validate_import_params({**CLOCK, "ignore_lines": ["legacy"]})
    assert validate_import_params({})
    assert validate_import_params({"callees": []})
    assert validate_import_params({"callees": "now"})
    assert validate_import_params({"callees": ["time."]})
    assert validate_import_params({"callees": ["now("]})
    assert validate_import_params({**CLOCK, "ignore_lines": ["("]})
