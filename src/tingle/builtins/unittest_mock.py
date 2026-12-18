"""Templates for unittest.mock: the parts of a test suite that assert least."""

from __future__ import annotations

from tingle.pacts.config import MetricTemplate

__all__ = ["any_used", "own_return_value", "patch_used", "unspecced_mocks"]

any_used = MetricTemplate(
    type="symbol_uses",
    name="mock-any-uses",
    group="testing",
    description="`ANY` placeholders standing in for an assertion.",
    params={"symbol": "ANY"},
)

patch_used = MetricTemplate(
    type="symbol_uses",
    name="mock-patch-uses",
    group="testing",
    description="`mock.patch` uses: tests bound to the shape of the code.",
    params={"symbol": "patch"},
)

unspecced_mocks = MetricTemplate(
    type="regex_count",
    name="mock-no-spec",
    group="testing",
    description="Mocks built without `spec`: they accept calls the real object lacks.",
    # `spec` on a later line of the call is not seen: the call still counts.
    params={
        "pattern": r"\b(?:NonCallable)?(?:Magic|Async)?Mock\(",
        "ignore_lines": [r"spec(?:_set)?\s*="],
    },
)

own_return_value = MetricTemplate(
    type="regex_count",
    name="mock-own-return-value",
    group="testing",
    description="Results compared with a mock's own `return_value`: true by setup.",
    params={
        "pattern": (
            r"\bassert\b.*(?:(?:==|\bis)\s.*\.return_value\b"
            r"|\.return_value\s+(?:==|is)\s)"
        )
    },
)
