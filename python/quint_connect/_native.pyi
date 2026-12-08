from collections.abc import Sequence
from os import PathLike
from pathlib import Path

from . import (
    Action,
    ActionDriver,
    QuintValue,
    _DriverContextFactory,
    _ReplayOptions,
    _RunRequest,
)
from ._enums import DriverStage, QuintStage, WorkspaceStage

type _Path = str | PathLike[str]

class InvalidTraceError(Exception):
    trace_path: Path
    trace_index: int
    step_index: int | None
    reason: str

class EmptyTraceError(Exception):
    trace_path: Path | None
    trace_index: int | None
    step_index: int | None

class DriverError(Exception):
    trace_path: Path
    trace_index: int
    step_index: int | None
    stage: DriverStage
    seed: int | None
    artifact_path: Path | None
    artifact_error: OSError | None
    artifact_candidate: Path | None
    cleanup_error: OSError | None
    cleanup_deferred: bool
    workspace: Path | None
    driver_cleanup_error: BaseException | None

class StateMismatchError(AssertionError):
    trace_path: Path
    trace_index: int
    step_index: int
    action: Action
    expected: QuintValue
    actual: QuintValue
    diff: str
    seed: int | None
    artifact_path: Path | None
    artifact_error: OSError | None
    artifact_candidate: Path | None
    prefix_artifact_path: Path | None
    prefix_artifact_error: OSError | None
    cleanup_error: OSError | None
    cleanup_deferred: bool
    workspace: Path | None
    driver_cleanup_error: BaseException | None

class QuintError(Exception):
    seed: int | None
    stage: QuintStage
    exit_code: int | None
    signal: int | None
    stdout: bytes
    stderr: bytes
    executable: Path | None
    cleanup_error: OSError | None
    cleanup_deferred: bool
    workspace: Path | None

class WorkspaceError(Exception):
    seed: int | None
    stage: WorkspaceStage
    cleanup_error: OSError | None
    cleanup_deferred: bool
    workspace: Path | None

class IncompleteGenerationError(Exception):
    seed: int
    requested: int
    produced: int

def replay(
    paths: Sequence[_Path],
    context_factory: _DriverContextFactory[ActionDriver],
    selection: _ReplayOptions,
    /,
) -> None: ...
def run(
    request: _RunRequest,
    context_factory: _DriverContextFactory[ActionDriver],
    selection: _ReplayOptions,
    /,
) -> None: ...
def simulate(request: _RunRequest, /) -> bytes: ...
def trace_prefix(trace: bytes, step: int, /) -> bytes | None: ...
def trace_operations(
    trace: bytes, action_path: Sequence[str], /
) -> list[tuple[Action, dict[str, QuintValue]]] | None: ...
def prepare_candidate(
    source: bytes,
    candidate: bytes,
    retained: Sequence[int],
    action_path: Sequence[str],
    /,
) -> bytes | None: ...
def differing_fields(
    expected: QuintValue, actual: QuintValue, /
) -> list[list[str]]: ...
