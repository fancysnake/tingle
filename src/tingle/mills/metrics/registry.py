"""The metric-type table: every built-in metric, keyed by its config name."""

from __future__ import annotations

from tingle.mills.metrics.calls import call_count, call_count_diff
from tingle.mills.metrics.calls import validate_params as validate_call_params
from tingle.mills.metrics.config_lists import (
    ini_list_length,
    ini_list_length_diff,
    toml_list_length,
    toml_list_length_diff,
    toml_table_array,
    toml_table_array_diff,
    validate_ini_params,
    validate_toml_params,
    validate_toml_table_array_params,
)
from tingle.mills.metrics.counts import (
    file_count,
    file_count_diff,
    line_count,
    line_count_diff,
    validate_count_params,
)
from tingle.mills.metrics.import_calls import call_at_import, call_at_import_diff
from tingle.mills.metrics.import_calls import validate_params as validate_import_params
from tingle.mills.metrics.loops import assert_in_loop, assert_in_loop_diff
from tingle.mills.metrics.loops import validate_params as validate_loop_params
from tingle.mills.metrics.regex_count import (
    regex_count,
    regex_count_diff,
    regex_spread,
    regex_spread_diff,
)
from tingle.mills.metrics.regex_count import validate_params as validate_regex_params
from tingle.mills.metrics.symbol_uses import (
    symbol_spread,
    symbol_spread_diff,
    symbol_uses,
    symbol_uses_diff,
)
from tingle.mills.metrics.symbol_uses import validate_params as validate_symbol_params
from tingle.pacts.metrics import MetricType, ParamSchema

# A spread type is its counting sibling read per-file, so the two are
# configured identically: one schema each, shared by the pair, and a param
# added to the count cannot forget the spread.
_REGEX_PARAMS = ParamSchema(
    required=("pattern",),
    optional=("flags", "ignore_lines"),
    primary="pattern",
    validate=validate_regex_params,
)

_SYMBOL_PARAMS = ParamSchema(
    required=("symbol",),
    optional=("ignore_lines",),
    primary="symbol",
    validate=validate_symbol_params,
)

METRIC_TYPES: dict[str, MetricType] = {
    "regex_count": MetricType(
        name="regex_count",
        func=regex_count,
        params=_REGEX_PARAMS,
        description="Count regex matches in the files of the metric's ranges.",
        diff_func=regex_count_diff,
    ),
    "regex_spread": MetricType(
        name="regex_spread",
        func=regex_spread,
        params=_REGEX_PARAMS,
        description=(
            "Number of files a regex matches in: how far the pattern has spread."
        ),
        diff_func=regex_spread_diff,
    ),
    "symbol_uses": MetricType(
        name="symbol_uses",
        func=symbol_uses,
        params=_SYMBOL_PARAMS,
        description="Count references to a function or class in Python files.",
        diff_func=symbol_uses_diff,
    ),
    "symbol_spread": MetricType(
        name="symbol_spread",
        func=symbol_spread,
        params=_SYMBOL_PARAMS,
        description=(
            "Number of Python files referencing a function or class: how far "
            "it has spread."
        ),
        diff_func=symbol_spread_diff,
    ),
    "call_count": MetricType(
        name="call_count",
        func=call_count,
        params=ParamSchema(
            required=("callee",),
            optional=("keywords", "position", "ignore_lines"),
            primary="callee",
            validate=validate_call_params,
        ),
        description=(
            "Count calls to a function in Python files that pass none of the "
            "given keywords."
        ),
        diff_func=call_count_diff,
    ),
    "call_at_import": MetricType(
        name="call_at_import",
        func=call_at_import,
        params=ParamSchema(
            required=("callees",),
            optional=("ignore_lines",),
            primary="callees",
            primary_is_list=True,
            validate=validate_import_params,
        ),
        description=(
            "Count calls to the named functions that run when a Python file is "
            "imported."
        ),
        diff_func=call_at_import_diff,
    ),
    "assert_in_loop": MetricType(
        name="assert_in_loop",
        func=assert_in_loop,
        params=ParamSchema(optional=("ignore_lines",), validate=validate_loop_params),
        description="Count `assert` statements inside a loop body in Python files.",
        diff_func=assert_in_loop_diff,
    ),
    "toml_list_length": MetricType(
        name="toml_list_length",
        func=toml_list_length,
        params=ParamSchema(
            required=("key",),
            optional=("file",),
            primary="key",
            validate=validate_toml_params,
        ),
        description="Length of the list at a dotted key in a TOML file.",
        diff_func=toml_list_length_diff,
    ),
    "toml_table_array": MetricType(
        name="toml_table_array",
        func=toml_table_array,
        params=ParamSchema(
            required=("key",),
            optional=("file", "label", "explode"),
            primary="key",
            validate=validate_toml_table_array_params,
        ),
        description="Count entries of a TOML array of tables (e.g. mypy overrides).",
        diff_func=toml_table_array_diff,
    ),
    "ini_list_length": MetricType(
        name="ini_list_length",
        func=ini_list_length,
        params=ParamSchema(
            required=("file", "section", "option"), validate=validate_ini_params
        ),
        description="Number of entries in a comma/newline separated INI option.",
        diff_func=ini_list_length_diff,
    ),
    "file_count": MetricType(
        name="file_count",
        func=file_count,
        params=ParamSchema(optional=("over_lines",), validate=validate_count_params),
        description=(
            "Number of files in the metric's ranges; with over_lines, only "
            "those strictly longer than that many lines."
        ),
        diff_func=file_count_diff,
    ),
    "line_count": MetricType(
        name="line_count",
        func=line_count,
        description="Total number of lines in the files of the metric's ranges.",
        diff_func=line_count_diff,
    ),
}
