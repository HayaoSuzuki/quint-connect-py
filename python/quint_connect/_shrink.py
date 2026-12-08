"""Reduce a failing ITF trace by evaluating subsequences in Quint."""

import json
import os
import re
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory

from . import ShrinkModel, _native
from ._native import DriverError, EmptyTraceError, InvalidTraceError, StateMismatchError

_IDENTIFIER = r"[A-Za-z_][A-Za-z_0-9]*"


class _QuintTest:
    """Translate an explicit sequence to a named Quint test and collect its ITF."""

    def __init__(self, model: ShrinkModel, workspace: Path) -> None:
        if not all(re.fullmatch(_IDENTIFIER, part) for part in model.main.split("::")):
            message = "model.main must be a Quint module name"
            raise ValueError(message)
        spec = Path(model.spec).absolute()
        if not spec.is_file():
            raise FileNotFoundError(spec)
        if spec.suffix != ".qnt":
            message = "model.spec must be a .qnt file"
            raise ValueError(message)
        relative = (
            Path(os.path.relpath(spec, workspace)).as_posix().removesuffix(".qnt")
        )
        self._import = (
            f"import {model.main}.* from {json.dumps(relative, ensure_ascii=False)}"
        )
        suffix = workspace.name.removeprefix("quint-shrink-")
        self._module = f"quintConnectShrink_{suffix}"
        self._test = f"{self._module}Test"
        self._file = workspace / f"{self._module}.qnt"
        self._output = workspace / "candidate.itf.json"
        self._status = workspace / "status.json"
        self._command = [
            os.fspath(model.quint),
            "test",
            str(self._file),
            f"--main={self._module}",
            f"--backend={model.backend.value}",
            f"--match=^{self._test}$",
            "--seed=0",
            f"--out={self._status}",
            f"--out-itf={self._output}",
        ]

    def evaluate(self, expressions: Sequence[str]) -> bytes | None:
        """Return fresh model states, or None when the candidate test fails."""
        initial, *steps = expressions
        chain = f"({initial})" + "".join(f"\n    .then({step})" for step in steps)
        self._file.write_text(
            f"module {self._module} {{\n  {self._import}\n"
            f"  run {self._test} = {chain}\n}}\n",
            encoding="utf-8",
        )
        self._status.unlink(missing_ok=True)
        self._output.unlink(missing_ok=True)
        result = subprocess.run(self._command, check=False, capture_output=True)  # noqa: S603
        if result.returncode == 0:
            return self._output.read_bytes()
        if self._status.is_file():
            status = json.loads(self._status.read_bytes())
            if status.get("failed") == [self._test] and not status.get("errors"):
                return None
            diagnostics = "\n".join(error["explanation"] for error in status["errors"])
        else:
            diagnostics = result.stderr.decode(errors="replace").strip()
        message = (
            f"Quint candidate evaluation exited with {result.returncode}: {diagnostics}"
        )
        raise RuntimeError(message)


def _reduce(
    indices: tuple[int, ...],
    accept: Callable[[tuple[int, ...]], bool],
    max_attempts: int,
) -> None:
    """Try successively smaller contiguous deletions of intermediate steps."""
    width = len(indices) - 2
    rejected: set[tuple[int, ...]] = set()
    while width > 0 and max_attempts > 0:
        for start in range(1, len(indices) - 1, width):
            end = min(start + width, len(indices) - 1)
            candidate = indices[:start] + indices[end:]
            if candidate in rejected:
                continue
            if max_attempts == 0:
                return
            max_attempts -= 1
            if accept(candidate):
                indices = candidate
                width = len(indices) - 2
                break
            rejected.add(candidate)
        else:
            if width == 1:
                return
            width = (width + 1) // 2


def shrink_trace(  # noqa: PLR0913 - Bound replay and model evaluation have separate inputs.
    trace: Path,
    destination: Path,
    *,
    model: ShrinkModel,
    action_path: tuple[str, ...],
    check: Callable[[Path], None],
    max_attempts: int,
) -> None:
    """Find a shorter subsequence that reproduces the baseline mismatch."""
    if type(max_attempts) is not int or max_attempts < 1:
        message = "max_attempts must be a positive integer"
        raise ValueError(message)
    source = trace.read_bytes()
    destination = destination.absolute()
    if destination.exists():
        raise FileExistsError(destination)
    with TemporaryDirectory(
        prefix="quint-shrink-", dir=destination.parent
    ) as directory:
        best = Path(directory) / "best.itf.json"
        best.write_bytes(source)
        baseline = _baseline(best, check)
        prefix = _native.trace_prefix(source, baseline.step_index)
        if prefix is None:
            message = "could not extract the mismatch prefix"
            raise ValueError(message)
        best.write_bytes(prefix)
        if baseline.step_index > 1:
            _try_candidates(
                prefix,
                best,
                model,
                action_path,
                check,
                baseline=baseline,
                max_attempts=max_attempts,
            )
        # Publish atomically without replacing an existing file, including the input.
        os.link(best, destination)


def _baseline(path: Path, check: Callable[[Path], None]) -> StateMismatchError:
    try:
        check(path)
    except StateMismatchError as error:
        if error.driver_cleanup_error is not None:
            raise
        return error
    message = "source trace did not reproduce a state mismatch"
    raise ValueError(message)


def _try_candidates(  # noqa: PLR0913 - Preserve the replay configuration and baseline.
    prefix: bytes,
    best: Path,
    model: ShrinkModel,
    action_path: tuple[str, ...],
    check: Callable[[Path], None],
    *,
    baseline: StateMismatchError,
    max_attempts: int,
) -> None:
    operations = _native.trace_operations(prefix, action_path)
    if operations is None:
        message = "could not read operations from the mismatch prefix"
        raise ValueError(message)
    expressions = [model.operation(action, picks) for action, picks in operations]
    evaluator = _QuintTest(model, best.parent)
    candidate = best.with_name("replay.itf.json")
    fields = _native.differing_fields(baseline.expected, baseline.actual)

    def accept(indices: tuple[int, ...]) -> bool:
        data = evaluator.evaluate([expressions[index] for index in indices])
        if data is None:
            return False
        data = _native.prepare_candidate(prefix, data, indices, action_path)
        if data is None:
            return False
        candidate.write_bytes(data)
        try:
            check(candidate)
        except StateMismatchError as mismatch:
            if (
                mismatch.driver_cleanup_error is None
                and mismatch.step_index == len(indices) - 1
                and _native.differing_fields(mismatch.expected, mismatch.actual)
                == fields
            ):
                candidate.replace(best)
                return True
        except DriverError, EmptyTraceError, InvalidTraceError:
            return False
        return False

    _reduce(tuple(range(len(operations))), accept, max_attempts)
