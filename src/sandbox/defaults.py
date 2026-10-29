# -*- coding: utf-8 -*-
"""插件沙箱的默认模块名单。

只放两类东西：

1. **纯计算标准库**——运算、文本、容器、序列化、哈希，跑完就结束，不碰
   文件系统 / 网络 / 进程；
2. **宿主 API 的安全子集**——插件写 ``Module`` / ``PluginScript`` 必需的
   基类与异常，逐个名字列，不用 ``__all__``（它会把 ``read_json`` /
   ``write_json_atomic`` 这类任意路径 I/O 一起带出来）。

名单里**没有「整模块放行」这种写法**：标准库的名字逐个列在这里，宿主 API
（``src.*``）写 ``"__safe__"``，由模块自己的名字表决定。原因很直接——模块
命名空间里常挂着它自己 ``import`` 进来的模块（``calendar.sys``、``json.codecs``），
整模块放行等于把这些内部依赖一并交出去。
运行期还会再过滤一次值是模块对象的名字，双保险。

需要网络的插件（``socket`` / ``urllib.request``）要在自己的
``plugin.json`` 里写 ``sandbox.requires``，与用户配置并集合并后生效，
放宽项在信任确认里列给用户看。
"""
from __future__ import annotations

import copy
from typing import Any


DEFAULT_MODULES: dict[str, Any] = {
    "math": [
        "acos", "acosh", "asin", "asinh", "atan", "atan2",
        "atanh", "cbrt", "ceil", "comb", "copysign", "cos",
        "cosh", "degrees", "dist", "e", "erf", "erfc",
        "exp", "exp2", "expm1", "fabs", "factorial", "floor",
        "fma", "fmax", "fmin", "fmod", "frexp", "fsum",
        "gamma", "gcd", "hypot", "inf", "isclose", "isfinite",
        "isinf", "isnan", "isnormal", "isqrt", "issubnormal", "lcm",
        "ldexp", "lgamma", "log", "log10", "log1p", "log2",
        "modf", "nan", "nextafter", "perm", "pi", "pow",
        "prod", "radians", "remainder", "signbit", "sin", "sinh",
        "sqrt", "sumprod", "tan", "tanh", "tau", "trunc",
        "ulp",
    ],
    "cmath": [
        "acos", "acosh", "asin", "asinh", "atan", "atanh",
        "cos", "cosh", "e", "exp", "inf", "infj",
        "isclose", "isfinite", "isinf", "isnan", "log", "log10",
        "nan", "nanj", "phase", "pi", "polar", "rect",
        "sin", "sinh", "sqrt", "tan", "tanh", "tau",
    ],
    "decimal": [
        "BasicContext", "Clamped", "Context", "ConversionSyntax", "Decimal", "DecimalException",
        "DecimalTuple", "DefaultContext", "DivisionByZero", "DivisionImpossible", "DivisionUndefined", "ExtendedContext",
        "FloatOperation", "HAVE_CONTEXTVAR", "HAVE_THREADS", "IEEEContext", "IEEE_CONTEXT_MAX_BITS", "Inexact",
        "InvalidContext", "InvalidOperation", "MAX_EMAX", "MAX_PREC", "MIN_EMIN", "MIN_ETINY",
        "Overflow", "ROUND_05UP", "ROUND_CEILING", "ROUND_DOWN", "ROUND_FLOOR", "ROUND_HALF_DOWN",
        "ROUND_HALF_EVEN", "ROUND_HALF_UP", "ROUND_UP", "Rounded", "SPEC_VERSION", "Subnormal",
        "Underflow", "getcontext", "localcontext", "setcontext",
    ],
    "fractions": [
        "Fraction",
    ],
    "statistics": [
        "Counter", "Decimal", "Fraction", "LinearRegression", "NormalDist", "StatisticsError",
        "acos", "asin", "atan", "bisect_left", "bisect_right", "compress",
        "correlation", "cos", "cosh", "count", "covariance", "defaultdict",
        "erfc", "exp", "fabs", "fmean", "fsum", "geometric_mean",
        "groupby", "harmonic_mean", "hypot", "isfinite", "isinf", "itemgetter",
        "kde", "kde_random", "linear_regression", "log", "mean", "median",
        "median_grouped", "median_high", "median_low", "mode", "multimode", "namedtuple",
        "pi", "pstdev", "pvariance", "quantiles", "reduce", "repeat",
        "sin", "sqrt", "stdev", "sumprod", "tan", "tau",
        "variance",
    ],
    "random": [
        "BPF", "LOG4", "NV_MAGICCONST", "RECIP_BPF", "Random", "SG_MAGICCONST",
        "SystemRandom", "TWOPI", "betavariate", "binomialvariate", "choice", "choices",
        "expovariate", "gammavariate", "gauss", "getrandbits", "getstate", "lognormvariate",
        "main", "normalvariate", "paretovariate", "randbytes", "randint", "random",
        "randrange", "sample", "seed", "setstate", "shuffle", "triangular",
        "uniform", "vonmisesvariate", "weibullvariate",
    ],
    "re": [
        "A", "ASCII", "DEBUG", "DOTALL", "I", "IGNORECASE",
        "L", "LOCALE", "M", "MULTILINE", "Match", "NOFLAG",
        "Pattern", "PatternError", "RegexFlag", "S", "Scanner", "U",
        "UNICODE", "VERBOSE", "X", "compile", "error", "escape",
        "findall", "finditer", "fullmatch", "match", "prefixmatch", "purge",
        "search", "split", "sub", "subn",
    ],
    "string": [
        "Formatter", "Template", "ascii_letters", "ascii_lowercase", "ascii_uppercase", "capwords",
        "digits", "hexdigits", "octdigits", "printable", "punctuation", "whitespace",
    ],
    "textwrap": [
        "TextWrapper", "dedent", "fill", "indent", "shorten", "wrap",
    ],
    "difflib": [
        "Differ", "GenericAlias", "HtmlDiff", "IS_CHARACTER_JUNK", "IS_LINE_JUNK", "Match",
        "SequenceMatcher", "can_colorize", "context_diff", "diff_bytes", "get_close_matches", "get_theme",
        "ndiff", "restore", "unified_diff",
    ],
    "unicodedata": [
        "UCD", "bidirectional", "block", "category", "combining", "decimal",
        "decomposition", "digit", "east_asian_width", "extended_pictographic", "grapheme_cluster_break", "indic_conjunct_break",
        "is_normalized", "isxidcontinue", "isxidstart", "iter_graphemes", "lookup", "mirrored",
        "name", "normalize", "numeric", "ucd_3_2_0", "unidata_version",
    ],
    "html": [
        "escape", "unescape",
    ],
    "argparse": [
        "ArgumentParser", "Namespace", "ArgumentError", "ArgumentTypeError", "Action", "SUPPRESS",
        "REMAINDER", "PARSER", "ONE_OR_MORE", "ZERO_OR_MORE", "OPTIONAL",
    ],
    "collections": [
        "ChainMap", "Counter", "OrderedDict", "UserDict", "UserList", "UserString",
        "defaultdict", "deque", "namedtuple",
    ],
    "array": [
        "ArrayType", "array", "typecodes",
    ],
    "heapq": [
        "heapify", "heapify_max", "heappop", "heappop_max", "heappush", "heappush_max",
        "heappushpop", "heappushpop_max", "heapreplace", "heapreplace_max", "merge", "nlargest",
        "nsmallest",
    ],
    "bisect": [
        "bisect", "bisect_left", "bisect_right", "insort", "insort_left", "insort_right",
    ],
    "queue": [
        "Empty", "Full", "LifoQueue", "PriorityQueue", "Queue", "ShutDown",
        "SimpleQueue", "deque", "heappop", "heappush", "time",
    ],
    "itertools": [
        "accumulate", "batched", "chain", "combinations", "combinations_with_replacement", "compress",
        "count", "cycle", "dropwhile", "filterfalse", "groupby", "islice",
        "pairwise", "permutations", "product", "repeat", "starmap", "takewhile",
        "tee", "zip_longest",
    ],
    "functools": [
        "FunctionType", "GenericAlias", "MappingProxyType", "MethodType", "Placeholder", "RLock",
        "UnionType", "WRAPPER_ASSIGNMENTS", "WRAPPER_UPDATES", "cache", "cached_property", "cmp_to_key",
        "get_cache_token", "itemgetter", "lru_cache", "namedtuple", "partial", "partialmethod",
        "recursive_repr", "reduce", "singledispatch", "singledispatchmethod", "total_ordering", "update_wrapper",
        "wraps",
    ],
    "operator": [
        "add", "sub", "mul", "matmul", "truediv", "floordiv",
        "mod", "pow", "neg", "pos", "abs", "invert",
        "lshift", "rshift", "and_", "or_", "xor", "eq",
        "ne", "lt", "le", "gt", "ge", "not_",
        "truth", "is_", "is_not", "contains", "countOf", "indexOf",
        "itemgetter", "length_hint",
    ],
    "json": [
        "JSONDecodeError", "JSONDecoder", "JSONEncoder", "detect_encoding", "dump", "dumps",
        "load", "loads",
    ],
    "base64": [
        "MAXBINSIZE", "MAXLINESIZE", "a85decode", "a85encode", "b16decode", "b16encode",
        "b32decode", "b32encode", "b32hexdecode", "b32hexencode", "b64decode", "b64encode",
        "b85decode", "b85encode", "bytes_types", "decode", "decodebytes", "encode",
        "encodebytes", "main", "standard_b64decode", "standard_b64encode", "urlsafe_b64decode", "urlsafe_b64encode",
        "z85decode", "z85encode",
    ],
    "binascii": [
        "ASCII85_ALPHABET", "BASE32HEX_ALPHABET", "BASE32_ALPHABET", "BASE64_ALPHABET", "BASE85_ALPHABET", "BINHEX_ALPHABET",
        "CRYPT_ALPHABET", "Error", "Incomplete", "URLSAFE_BASE64_ALPHABET", "UU_ALPHABET", "Z85_ALPHABET",
        "a2b_ascii85", "a2b_base32", "a2b_base64", "a2b_base85", "a2b_hex", "a2b_qp",
        "a2b_uu", "b2a_ascii85", "b2a_base32", "b2a_base64", "b2a_base85", "b2a_hex",
        "b2a_qp", "b2a_uu", "crc32", "crc_hqx", "hexlify", "unhexlify",
    ],
    "struct": [
        "Struct", "calcsize", "error", "iter_unpack", "pack", "pack_into",
        "unpack", "unpack_from",
    ],
    "hashlib": [
        "algorithms_available", "algorithms_guaranteed", "blake2b", "blake2s", "file_digest", "md5",
        "new", "pbkdf2_hmac", "scrypt", "sha1", "sha224", "sha256",
        "sha384", "sha3_224", "sha3_256", "sha3_384", "sha3_512", "sha512",
        "shake_128", "shake_256",
    ],
    "hmac": [
        "HMAC", "compare_digest", "digest", "digest_size", "new", "trans_36",
        "trans_5C",
    ],
    "secrets": [
        "DEFAULT_ENTROPY", "SystemRandom", "choice", "compare_digest", "randbelow", "randbits",
        "token_bytes", "token_hex", "token_urlsafe",
    ],
    "uuid": [
        "UUID", "uuid4", "uuid5", "NAMESPACE_DNS", "NAMESPACE_URL", "NAMESPACE_OID",
        "NAMESPACE_X500",
    ],
    "typing": [
        "Any", "Optional", "Union", "Callable", "Iterable", "Iterator",
        "Sequence", "Mapping", "MutableMapping", "MutableSequence", "Set", "FrozenSet",
        "Tuple", "List", "Dict", "Type", "Generic", "TypeVar",
        "Protocol", "TypedDict", "NamedTuple", "Literal", "Final", "ClassVar",
        "TYPE_CHECKING", "cast", "overload", "runtime_checkable", "NoReturn", "Never",
        "Self", "Annotated", "Generator", "AsyncGenerator", "AsyncIterable", "AsyncIterator",
        "Awaitable", "Coroutine", "ContextManager", "AsyncContextManager", "Pattern", "Match",
        "TypeAlias", "NotRequired", "Required", "Unpack", "TypeGuard", "ParamSpec",
        "Concatenate", "OrderedDict", "DefaultDict", "Counter", "Deque", "ChainMap",
        "AbstractSet", "Text", "get_args", "get_origin", "is_typeddict",
    ],
    "abc": [
        "ABC", "ABCMeta", "abstractclassmethod", "abstractmethod", "abstractproperty", "abstractstaticmethod",
        "get_cache_token", "update_abstractmethods",
    ],
    "enum": [
        "CONFORM", "CONTINUOUS", "DynamicClassAttribute", "EJECT", "Enum", "EnumCheck",
        "EnumDict", "EnumMeta", "EnumType", "Flag", "FlagBoundary", "IntEnum",
        "IntFlag", "KEEP", "MappingProxyType", "NAMED_FLAGS", "ReprEnum", "STRICT",
        "StrEnum", "UNIQUE", "auto", "bin", "global_enum", "global_enum_repr",
        "global_flag_repr", "global_str", "member", "nonmember", "pickle_by_enum_name", "pickle_by_global_name",
        "property", "show_flag_values", "unique", "verify",
    ],
    "dataclasses": [
        "Field", "FrozenInstanceError", "InitVar", "KW_ONLY", "MISSING", "asdict",
        "astuple", "dataclass", "field", "fields", "is_dataclass", "make_dataclass",
        "recursive_repr", "replace",
    ],
    "contextlib": [
        "AbstractAsyncContextManager", "AbstractContextManager", "AsyncContextDecorator", "AsyncExitStack", "ContextDecorator", "ExitStack",
        "GenericAlias", "aclosing", "asynccontextmanager", "closing", "contextmanager", "deque",
        "nullcontext", "suppress", "wraps",
    ],
    "pprint": [
        "PrettyPrinter", "isreadable", "isrecursive", "pformat", "pp", "pprint",
        "saferepr",
    ],
    "weakref": [
        "CallableProxyType", "KeyedRef", "ProxyType", "ProxyTypes", "ReferenceType", "WeakKeyDictionary",
        "WeakMethod", "WeakSet", "WeakValueDictionary", "finalize", "getweakrefcount", "getweakrefs",
        "proxy", "ref",
    ],
    "datetime": [
        "MAXYEAR", "MINYEAR", "UTC", "date", "datetime", "datetime_CAPI",
        "time", "timedelta", "timezone", "tzinfo",
    ],
    "time": [
        "altzone", "asctime", "ctime", "daylight", "get_clock_info", "gmtime",
        "localtime", "mktime", "monotonic", "monotonic_ns", "perf_counter", "perf_counter_ns",
        "process_time", "process_time_ns", "sleep", "strftime", "strptime", "struct_time",
        "thread_time", "thread_time_ns", "time", "time_ns", "timezone", "tzname",
    ],
    "calendar": [
        "APRIL", "AUGUST", "Calendar", "DECEMBER", "Day", "EPOCH",
        "FEBRUARY", "FRIDAY", "HTMLCalendar", "IllegalMonthError", "IllegalWeekdayError", "IntEnum",
        "JANUARY", "JULY", "JUNE", "LocaleHTMLCalendar", "LocaleTextCalendar", "MARCH",
        "MAY", "MONDAY", "Month", "NOVEMBER", "OCTOBER", "SATURDAY",
        "SEPTEMBER", "SUNDAY", "THURSDAY", "TUESDAY", "TextCalendar", "WEDNESDAY",
        "c", "calendar", "day_abbr", "day_name", "different_locale", "error",
        "firstweekday", "format", "formatstring", "global_enum", "isleap", "leapdays",
        "main", "mdays", "month", "month_abbr", "month_name", "monthcalendar",
        "monthrange", "prcal", "prmonth", "prweek", "repeat", "setfirstweekday",
        "standalone_month_abbr", "standalone_month_name", "timegm", "week", "weekday", "weekheader",
    ],
    "urllib": {
        "parse": [
            "DefragResult", "DefragResultBytes", "ParseResult", "ParseResultBytes", "ResultBase", "SplitResult",
            "SplitResultBytes", "clear_cache", "namedtuple", "non_hierarchical", "parse_qs", "parse_qsl",
            "quote", "quote_from_bytes", "quote_plus", "scheme_chars", "splitattr", "splithost",
            "splitnport", "splitpasswd", "splitport", "splitquery", "splittag", "splittype",
            "splituser", "splitvalue", "to_bytes", "unquote", "unquote_plus", "unquote_to_bytes",
            "unwrap", "urldefrag", "urlencode", "urljoin", "urlparse", "urlsplit",
            "urlunparse", "urlunsplit", "uses_fragment", "uses_netloc", "uses_params", "uses_query",
            "uses_relative",
        ],
    },
    "src": {
        "plugin": {
            "script": "__safe__",
        },
        "module": {
            "module": "__safe__",
            "context": "__safe__",
        },
        "facade": "__safe__",
        "core": {
            "types": "__safe__",
            "retry": "__safe__",
            "parallel": "__safe__",
            "console": "__safe__",
            "text": "__safe__",
        },
        "resource": {
            "asset": "__safe__",
            "links": "__safe__",
            "uri": "__safe__",
        },
        "typecheck": "__safe__",
        "pipeline": {
            "guards": "__safe__",
        },
    },
}


def default_modules() -> dict[str, Any]:
    """返回默认名单的深拷贝，避免配置字段的默认值被就地改写。"""
    return copy.deepcopy(DEFAULT_MODULES)


__all__ = ["DEFAULT_MODULES", "default_modules"]
