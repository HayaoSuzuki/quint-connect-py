"""Run Quint model traces against a Python driver."""

from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, Required, TypedDict, Unpack, cast, overload

from . import _native
from ._context import WithContext
from ._diagnostics import detail_logging_enabled, logging_enabled
from ._enums import Backend, DriverStage, QuintStage, WorkspaceStage
from ._native import (
    DriverError,
    EmptyTraceError,
    IncompleteGenerationError,
    InvalidTraceError,
    QuintError,
    StateMismatchError,
    WorkspaceError,
)

__all__ = [
    "Action",
    "ActionDriver",
    "Backend",
    "Driver",
    "DriverError",
    "DriverStage",
    "EmptyTraceError",
    "IncompleteGenerationError",
    "InvalidTraceError",
    "NamedTest",
    "NamedTests",
    "QuintError",
    "QuintMap",
    "QuintSet",
    "QuintStage",
    "QuintValue",
    "ShrinkModel",
    "Simulation",
    "StateComparison",
    "StateMismatchError",
    "WorkspaceError",
    "WorkspaceStage",
    "replay",
    "run",
    "shrink",
]

type FilePath = str | PathLike[str]
type QuintValue = (
    bool
    | int
    | str
    | list[QuintValue]
    | tuple[QuintValue, ...]
    | dict[str, QuintValue]
    | QuintSet
    | QuintMap
)


@dataclass(frozen=True, slots=True, init=False)
class QuintSet:
    """A Quint set whose elements may be compound values."""

    values: tuple[QuintValue, ...]

    def __init__(self, values: Iterable[QuintValue]) -> None:
        """Take a snapshot of the input elements."""
        object.__setattr__(self, "values", tuple(values))


@dataclass(frozen=True, slots=True, init=False)
class QuintMap:
    """A Quint map whose keys may be compound values."""

    entries: tuple[tuple[QuintValue, QuintValue], ...]

    def __init__(self, entries: Iterable[tuple[QuintValue, QuintValue]]) -> None:
        """Take a snapshot of the input entries."""
        object.__setattr__(self, "entries", tuple(entries))


@dataclass(frozen=True, slots=True)
class Action:
    """The operation name and its named arguments for this step."""

    name: str
    arguments: dict[str, QuintValue]


class ActionDriver(Protocol):
    """Apply model operations in an operation-only replay."""

    def step(self, action: Action, /) -> None:
        """Apply the operation to this trace state."""


class Driver(ActionDriver, Protocol):
    """Apply model operations and observe implementation state."""

    def observe(self) -> QuintValue:
        """Return the state that the trace compares."""


@dataclass(frozen=True, slots=True, kw_only=True)
class _ModelConfig:
    main: str | None = None
    max_samples: int | None = None


@dataclass(frozen=True, slots=True)
class Simulation(_ModelConfig):
    """Generate traces using Quint simulation."""

    spec: FilePath
    init: str | None = field(default=None, kw_only=True)
    step: str | None = field(default=None, kw_only=True)
    n_traces: int = field(default=1, kw_only=True)
    max_steps: int | None = field(default=None, kw_only=True)


@dataclass(frozen=True, slots=True)
class NamedTest(_ModelConfig):
    """Generate traces from one named Quint test."""

    spec: FilePath
    test: str = field(kw_only=True)


@dataclass(frozen=True, slots=True)
class NamedTests(_ModelConfig):
    """Generate traces for the tests that match a Quint CLI regular expression."""

    spec: FilePath
    pattern: str = field(kw_only=True)


@dataclass(frozen=True, slots=True)
class ShrinkModel:
    """Map each operation and its recorded picks to a deterministic Quint action."""

    spec: FilePath
    main: str = field(kw_only=True)
    operation: Callable[[Action, dict[str, QuintValue]], str] = field(kw_only=True)
    quint: FilePath = field(kw_only=True)
    backend: Backend = field(default=Backend.RUST, kw_only=True)


@dataclass(frozen=True, slots=True)
class StateComparison:
    """Transform the expected value before comparing it with the observed value."""

    transform_expected: Callable[[QuintValue], QuintValue] | None = None
    equals: Callable[[QuintValue, QuintValue], bool] | None = None


_DEFAULT_COMPARISON = StateComparison()


class _ReplayOptions(TypedDict):
    action_path: Sequence[str]
    state_path: Sequence[str]
    comparison: StateComparison | None
    log_replay: bool
    log_steps: bool


def _replay_options(
    action_path: Sequence[str],
    state_path: Sequence[str],
    comparison: StateComparison | None,
) -> _ReplayOptions:
    return {
        "action_path": action_path,
        "state_path": state_path,
        "comparison": comparison,
        "log_replay": logging_enabled(),
        "log_steps": detail_logging_enabled(),
    }


class _SimulationMode(TypedDict):
    init: str | None
    step: str | None
    n_traces: int
    max_steps: int | None


class _NamedTestMode(TypedDict):
    test: str


class _PatternTestMode(TypedDict):
    pattern: str


type _GenerationMode = _SimulationMode | _NamedTestMode | _PatternTestMode


class _RunRequest(TypedDict):
    spec: FilePath
    quint: FilePath
    main: str | None
    max_samples: int | None
    mode: _GenerationMode
    seed: int | None
    backend: str | None
    artifact_dir: FilePath | None


def _unsigned(name: str, value: int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 2**64:
        message = f"{name} must be an integer in the range 0..2**64"
        raise ValueError(message)
    return value


type _DriverFactory[T: ActionDriver] = Callable[[], T]
type _DriverContextFactory[T: ActionDriver] = Callable[[], AbstractContextManager[T]]


def _context_factory(
    factory: _DriverFactory[ActionDriver] | None,
    context: _DriverContextFactory[ActionDriver] | None,
) -> _DriverContextFactory[ActionDriver]:
    if factory is not None and context is None:
        return lambda: nullcontext(factory())
    if context is not None and factory is None:
        return lambda: WithContext(context)
    message = "supply exactly one of driver_factory and driver_context"
    raise TypeError(message)


if TYPE_CHECKING:
    from typing_extensions import TypedDict as _KeywordDict

    # Closed keyword groups keep overloads compatible with the explicit signatures.
    # The backport is only needed by type checkers targeting Python 3.14.
    class _SelectionKeywords(_KeywordDict, total=False):
        action_path: Sequence[str]
        state_path: Sequence[str]

    class _ReplayKeywords(_SelectionKeywords, closed=True):
        pass

    class _RunKeywords(_SelectionKeywords, total=False, closed=True):
        quint: Required[FilePath]
        seed: int | None
        backend: Backend | None
        artifact_dir: FilePath | None


@overload
def replay(
    traces: FilePath | Sequence[FilePath],
    driver_factory: _DriverFactory[Driver],
    *,
    driver_context: None = None,
    comparison: StateComparison | None = _DEFAULT_COMPARISON,
    **kwargs: Unpack[_ReplayKeywords],
) -> None: ...


@overload
def replay(
    traces: FilePath | Sequence[FilePath],
    driver_factory: None = None,
    *,
    driver_context: _DriverContextFactory[Driver],
    comparison: StateComparison | None = _DEFAULT_COMPARISON,
    **kwargs: Unpack[_ReplayKeywords],
) -> None: ...


@overload
def replay(
    traces: FilePath | Sequence[FilePath],
    driver_factory: _DriverFactory[ActionDriver],
    *,
    driver_context: None = None,
    comparison: None,
    **kwargs: Unpack[_ReplayKeywords],
) -> None: ...


@overload
def replay(
    traces: FilePath | Sequence[FilePath],
    driver_factory: None = None,
    *,
    driver_context: _DriverContextFactory[ActionDriver],
    comparison: None,
    **kwargs: Unpack[_ReplayKeywords],
) -> None: ...


def replay(  # noqa: PLR0913 - The documented options are keyword-only.
    traces: FilePath | Sequence[FilePath],
    driver_factory: _DriverFactory[ActionDriver] | None = None,
    *,
    driver_context: _DriverContextFactory[ActionDriver] | None = None,
    action_path: Sequence[str] = (),
    state_path: Sequence[str] = (),
    comparison: StateComparison | None = _DEFAULT_COMPARISON,
) -> None:
    """Replay each saved trace with a fresh driver and close its context."""
    paths = (
        [cast("FilePath", traces)] if isinstance(traces, (str, PathLike)) else traces
    )
    options = _replay_options(action_path, state_path, comparison)
    _native.replay(paths, _context_factory(driver_factory, driver_context), options)


@overload
def run(
    config: Simulation | NamedTest | NamedTests,
    driver_factory: _DriverFactory[Driver],
    *,
    driver_context: None = None,
    comparison: StateComparison | None = _DEFAULT_COMPARISON,
    **kwargs: Unpack[_RunKeywords],
) -> None: ...


@overload
def run(
    config: Simulation | NamedTest | NamedTests,
    driver_factory: None = None,
    *,
    driver_context: _DriverContextFactory[Driver],
    comparison: StateComparison | None = _DEFAULT_COMPARISON,
    **kwargs: Unpack[_RunKeywords],
) -> None: ...


@overload
def run(
    config: Simulation | NamedTest | NamedTests,
    driver_factory: _DriverFactory[ActionDriver],
    *,
    driver_context: None = None,
    comparison: None,
    **kwargs: Unpack[_RunKeywords],
) -> None: ...


@overload
def run(
    config: Simulation | NamedTest | NamedTests,
    driver_factory: None = None,
    *,
    driver_context: _DriverContextFactory[ActionDriver],
    comparison: None,
    **kwargs: Unpack[_RunKeywords],
) -> None: ...


def run(  # noqa: PLR0913 - The documented options are keyword-only.
    config: Simulation | NamedTest | NamedTests,
    driver_factory: _DriverFactory[ActionDriver] | None = None,
    *,
    driver_context: _DriverContextFactory[ActionDriver] | None = None,
    quint: FilePath,
    seed: int | None = None,
    backend: Backend | None = None,
    action_path: Sequence[str] = (),
    state_path: Sequence[str] = (),
    comparison: StateComparison | None = _DEFAULT_COMPARISON,
    artifact_dir: FilePath | None = None,
) -> None:
    """Generate Quint traces and replay each with its own driver lifetime."""
    request = _run_request(config, quint, seed, backend, artifact_dir)
    options = _replay_options(action_path, state_path, comparison)
    _native.run(request, _context_factory(driver_factory, driver_context), options)


def _run_request(
    config: Simulation | NamedTest | NamedTests,
    quint: FilePath,
    seed: int | None,
    backend: Backend | None,
    artifact_dir: FilePath | None = None,
) -> _RunRequest:
    seed = _unsigned("seed", seed)
    if backend is not None and not isinstance(backend, Backend):
        message = "backend must be a Backend member"
        raise TypeError(message)
    if isinstance(config, Simulation):
        traces = _unsigned("n_traces", config.n_traces)
        if traces is None:
            message = "n_traces must be an integer"
            raise ValueError(message)
        mode: _GenerationMode = {
            "init": config.init,
            "step": config.step,
            "n_traces": traces,
            "max_steps": _unsigned("max_steps", config.max_steps),
        }
    elif isinstance(config, NamedTest):
        mode = _NamedTestMode(test=config.test)
    elif isinstance(config, NamedTests):
        mode = _PatternTestMode(pattern=config.pattern)
    else:
        message = "config must be Simulation, NamedTest, or NamedTests"
        raise TypeError(message)
    return {
        "spec": config.spec,
        "quint": quint,
        "main": config.main,
        "max_samples": _unsigned("max_samples", config.max_samples),
        "mode": mode,
        "seed": seed,
        "backend": None if backend is None else backend.value,
        "artifact_dir": artifact_dir,
    }


def shrink(  # noqa: PLR0913 - The documented options are keyword-only.
    trace: FilePath,
    destination: FilePath,
    driver_factory: _DriverFactory[Driver] | None = None,
    *,
    model: ShrinkModel,
    driver_context: _DriverContextFactory[Driver] | None = None,
    action_path: Sequence[str] = (),
    state_path: Sequence[str] = (),
    comparison: StateComparison = _DEFAULT_COMPARISON,
    max_attempts: int = 100,
) -> None:
    """Write a shortened failing trace to a new ITF file.

    Keep initialization and the first mismatching operation. Recompute states
    in Quint after deleting intermediate operations, then replay each candidate
    with a fresh driver. The source trace must reproduce a state mismatch.
    """
    from ._shrink import shrink_trace  # noqa: PLC0415 - The shrinker uses this API.

    context = _context_factory(driver_factory, driver_context)
    options = _replay_options(action_path, state_path, comparison)

    def check(path: Path) -> None:
        _native.replay([path], context, options)

    shrink_trace(
        Path(trace),
        Path(destination),
        model=model,
        action_path=tuple(options["action_path"]),
        check=check,
        max_attempts=max_attempts,
    )
