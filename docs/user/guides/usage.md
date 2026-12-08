# Generate and replay Quint traces

## Install with uv

In a uv project with a `requires-python` range within `>=3.14,<3.16`, add
Quint Connect to the development dependency group.

```sh
uv add --group dev quint-connect-py
```

To start a new project in an empty directory, initialize it first.

```sh
uv init --bare --python '>=3.14,<3.16'
uv add --group dev quint-connect-py
```

Use `uv run` to run Python or your test command in the project environment.
The Python import is `quint_connect`.

## Write a driver

Implement `step(action)` to apply an operation through the public API of the code
under test. Implement `observe()` to return the state you want to compare with
the model. Read the operation name from `action.name` and its named arguments
from `action.arguments`. Handle initialization through the operation recorded
at step 0. Quint records an empty name for anonymous operations.

Provide a factory that returns a fresh driver each time Quint Connect calls it.
If a driver owns resources, supply `driver_context` as a factory that opens a
context manager yielding the driver. For example, given your test harness's
`open_environment` and `TestDriver`:

```python
from contextlib import contextmanager
from quint_connect import replay


@contextmanager
def driver_context():
    with open_environment() as environment:
        yield TestDriver(environment)


replay(["first.itf.json", "second.itf.json"], driver_context=driver_context)
```

Quint Connect opens the context using Python's `with` protocol after validating
the trace, and closes it before the next trace starts. Supply either the driver
factory or `driver_context`.
On failure, the context receives the original driver exception or a
`StateMismatchError`. Quint Connect raises that same `StateMismatchError`
instance to the caller, including any notes added during exit. Diagnostics
that depend on artifact storage or cleanup are attached after exit.
A context manager's return value cannot suppress the replay failure.
A failure during exit produces `DriverError` with `DriverStage.EXIT` if the
trace passed. If exit raises a separate exception after replay failed, that
exception is available as `driver_cleanup_error` on the replay error.

## Configure state comparison

By default, Quint Connect compares the model value selected by `state_path`
with the value the driver returns from `observe()`. Use `comparison=None` for
an operation-only test. The driver only needs `step()`. Quint Connect still
validates the ITF structure and all operations before opening the driver and
closes the driver context as usual. This mode ignores `state_path`.

```python
replay("counter.itf.json", OperationDriver, comparison=None)
```

For a custom comparison, pass a `StateComparison` to `run()` or `replay()`.
`transform_expected` takes the selected model value and returns a Quint value.
`equals` receives the resulting expected value and the observed value, in that
order, and returns a Boolean. With only a transform, comparison still uses
Quint value equality.

```python
from quint_connect import QuintValue, StateComparison, replay


def within_one(expected: QuintValue, actual: QuintValue) -> bool:
    assert type(expected) is int
    assert type(actual) is int
    return abs(expected - actual) <= 1


replay(
    "counter.itf.json",
    CounterDriver,
    state_path=("count",),
    comparison=StateComparison(equals=within_one),
)
```

A callback failure produces `DriverError` with `DriverStage.COMPARE` and the
original cause. A rejected comparison produces `StateMismatchError`.
Its `expected` and `actual` attributes contain the values used for comparison,
including any transformation of the expected value.

## Replay a saved ITF trace

```python
from quint_connect import replay

replay("counter.itf.json", CounterDriver, state_path=("count",))
```

With this selection, `replay()` compares `count` in each trace state with the
value returned by `observe()`. Implement `CounterDriver` for the code under
test. After installing a compatible wheel, you can replay saved ITF traces
offline.

## Generate traces with Quint

```python
from quint_connect import Backend, Simulation, run

run(
    Simulation("counter.qnt", n_traces=10),
    CounterDriver,
    quint="/path/to/quint",
    seed=42,
    backend=Backend.RUST,
    state_path=("count",),
)
```

Quint Connect supports the Rust and TypeScript backends of Quint 0.35.0.
To generate traces from a named test, pass
`NamedTest("counter.qnt", test="roundTripTest")` and set `action_path` to the
field path where the model records the operation. `StateMismatchError` and
`DriverError` from generated traces expose `seed` and `artifact_path`. Pass
the saved ITF to `replay()` with the same driver and selectors. When saving a
failed trace, `run()` creates `artifact_dir` and any missing parent directories,
then writes the trace to its own subdirectory. Relative paths are resolved
against the caller's working directory. If creating the directory or saving the
trace fails, the original error carries the OS error in `artifact_error`.

Use enum members such as `Backend.RUST` for evaluator selection and
`DriverStage.APPLY`, `QuintStage.LOOKUP`, or `WorkspaceStage.RESERVE` to
inspect failure stages.

To select several named tests in one Quint invocation, pass a Quint
`--match` regular expression using `NamedTests`. As with `NamedTest`, use an
`action_path` that applies to every selected test.

```python
from quint_connect import NamedTests, run

run(
    NamedTests("counter_tests.qnt", pattern=r"^(increment|decrement)Test$"),
    CounterDriver,
    quint="quint",
    action_path=("op",),
    state_path=("count",),
)
```

## Shorten a failing trace

When `run()` saves a trace for a `StateMismatchError`, it also saves a separate
ITF containing states 0 through the first mismatch, inclusive. Use
`error.prefix_artifact_path` with `replay()` and the original selectors to
reproduce the mismatch without Quint. The full trace is available at
`error.artifact_path`. An OS error while writing the prefix is available at
`error.prefix_artifact_error`.

Use `shrink()` to try removing operations from a saved ITF. Pass the same
driver, selectors and comparison you used for replay. `ShrinkModel.operation`
maps a recorded `Action` and a dictionary of simulation picks to a deterministic
expression in the specified Quint module. The picks dictionary is empty for a
named test. The mapping includes the initializer and uses the recorded inputs
to select concrete transitions. When simulation chooses a value
with `oneOf()`, factor the guarded transition into a parameterized action so
the simulation and the mapping can call it with the chosen value. Keep the
choice's eligibility check in that action. For example, an action corresponding
to `nondet job = eligibleJobs.oneOf()` should check `job.in(eligibleJobs)` in
the current model state. The mapping is responsible for selecting the same
transition and checking its guards. The shrinker carries original MBT metadata
into the result because Quint's named-test output contains model states without
that metadata.

For the example counter with operations recorded in `op`:

```python
from quint_connect import Action, QuintValue, ShrinkModel, shrink


def counter_operation(action: Action, _picks: dict[str, QuintValue]) -> str:
    if action.name == "Reset":
        return "init"
    if action.name == "Add" and action.arguments == {"delta": 1}:
        return "step"
    raise ValueError(f"unexpected counter operation: {action}")


shrink(
    "failed.itf.json",
    "shortened.itf.json",
    CounterDriver,
    model=ShrinkModel(
        "examples/counter.qnt",
        main="counter",
        operation=counter_operation,
        quint="quint",
    ),
    action_path=("op",),
    state_path=("count",),
)
```

Quint recomputes the expected states for each candidate, and a fresh driver
replays it. A candidate must start from the same model state and reproduce the
first mismatch on the retained final operation and the same observation
fields. For a record, field paths are compared recursively. Other values are
compared as a whole field. Every retained operation keeps its original
arguments and picks.

`shrink()` tries up to `max_attempts` candidates (100 by default) and writes
the shortest trace it found. If every candidate is rejected, it writes the
prefix through the original mismatch. The destination must be a new file.
Pass the result to `replay()` with the same options in an environment with
Python and the package installed.

## Read replay diagnostics

Quint Connect logs trace numbers and filenames at `INFO`. At `DEBUG` it also
logs each operation, the selected model value, and the observed value.
Configure the Python logger named `quint_connect`. For live logs in pytest,
run `uv run pytest --log-cli-level=DEBUG`.

A state mismatch includes a unified diff in the exception message and the
`diff` attribute when the values have different printable representations.
The structured attributes also work with custom comparison rules that reject
two identically displayed values.

## Run from pytest

Call `run()` or `replay()` inside a test function. The calls work with
`pytest -n 2`. Each call to `run()` generates traces in its own working
directory, and several workers can read the same saved trace. If drivers write
to a database or files, have the factory allocate separate resources as needed.

### Explore seeds and shrink traces with Hypothesis

Install the Hypothesis extra and pytest.

```sh
uv add --group dev 'quint-connect-py[hypothesis]' pytest
```

Pass `quint_connect.hypothesis.traces()` to `@given`. The strategy draws
a seed and decides which operations to keep. It always keeps initialization.
For a subsequence with gaps, Quint re-evaluates the retained operations using
`ShrinkModel.operation` to preserve their arguments and nondeterministic picks.
Candidates with disabled operations are discarded. For a prefix, the original
expected states already apply.

Use the `counter_operation` mapping defined in the
[trace shortening example](#shorten-a-failing-trace).

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from hypothesis import HealthCheck, given, settings, strategies as st
from quint_connect import ShrinkModel, replay
from quint_connect.hypothesis import Trace, traces

counter_model = ShrinkModel(
    "examples/counter.qnt",
    main="counter",
    operation=counter_operation,
    quint="quint",
)


@settings(
    max_examples=20,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
@given(
    trace=traces(
        counter_model,
        max_steps=20,
        seeds=st.integers(min_value=0, max_value=1023),
        action_path=("op",),
    ),
)
def test_counter_trace(trace: Trace) -> None:
    with TemporaryDirectory() as directory:
        path = Path(directory) / "counter.itf.json"
        path.write_bytes(trace.itf)
        replay(path, CounterDriver, action_path=("op",), state_path=("count",))
```

Omit `seeds` to explore the full unsigned 64-bit range. You can draw other
inputs alongside the trace with `@given`. Keep the Quint version, model, and
driver behavior stable across examples so Hypothesis can rerun its choices.
The settings in the example account for Quint subprocesses during generation
and set the number of generated examples.

The failure report shows the simulation seed and the retained operation
indices. The seed identifies the original simulation, and the indices
identify the subsequence. Hypothesis uses the test result to shrink both.
Set `print_blob=True` in `@settings` to get a `@reproduce_failure` decorator
when the test fails. To save the resulting ITF for offline replay, reproduce
that example and write `trace.itf` to a fixture file.

### Generate and shrink simulation inputs directly

To explore simulation inputs with `run()`, add the test dependencies to your uv project.

```sh
uv add --group dev pytest hypothesis
```

Use `st.integers()` to generate a Quint seed and a step limit. Hypothesis can
shrink both inputs. The step limit varies the length of this deterministic
counter example. In a model with nondeterministic actions, the seed also
varies the choices Quint makes.

```python
from hypothesis import given, settings, strategies as st
from quint_connect import Backend, Simulation, StateMismatchError, run


@settings(deadline=None)
@given(
    seed=st.integers(min_value=0, max_value=2**64 - 1),
    max_steps=st.integers(min_value=1, max_value=20),
)
def test_counter_follows_model(seed: int, max_steps: int) -> None:
    try:
        run(
            Simulation("examples/counter.qnt", max_steps=max_steps),
            CounterDriver,
            quint="quint",
            backend=Backend.RUST,
            seed=seed,
            action_path=("op",),
            state_path=("count",),
            artifact_dir="_build/quint-connect",
        )
    except StateMismatchError as error:
        trace = error.prefix_artifact_path or error.artifact_path
        if trace is not None:
            error.add_note(f"Saved ITF for shrink(): {trace}")
        raise
```

Save the test alongside your driver and run it with `uv run pytest`.
Each example starts a Quint process, so the test disables Hypothesis's
per-example deadline. The failure report shows the reduced `seed` and
`max_steps` and, when the run saves an ITF, the note gives its path.
Use the reported inputs with the same model, Quint version, and evaluator to
regenerate the trace.

### Shrink the operations in a saved trace

Pass the ITF path from the final Hypothesis failure report as the first
argument of the [`shrink()` example](#shorten-a-failing-trace). Use an existing
output directory and a new destination filename. Keep the same
driver, selectors, and comparison. Call `shrink()` outside the `@given` test
so candidate replays run only for the failure you choose to investigate.

Save the shortened ITF as `tests/fixtures/counter-regression.itf.json`. After
fixing the implementation, replay that fixture in a regression test.

```python
from quint_connect import replay


def test_counter_regression() -> None:
    replay(
        "tests/fixtures/counter-regression.itf.json",
        CounterDriver,
        action_path=("op",),
        state_path=("count",),
    )
```
