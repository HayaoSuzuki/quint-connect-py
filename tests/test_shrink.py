from collections.abc import Callable, Generator
from contextlib import contextmanager
from json import loads
from pathlib import Path
from shutil import which
from typing import override

import pytest
from hypothesis import HealthCheck, find, settings
from hypothesis import strategies as st
from quint_connect import (
    Action,
    Backend,
    NamedTest,
    QuintValue,
    ShrinkModel,
    Simulation,
    StateComparison,
    StateMismatchError,
    replay,
    run,
    shrink,
)
from quint_connect.hypothesis import Trace, traces

MODEL = Path(__file__).parent / "fixtures" / "shrinking.qnt"
MAIN = "shrink::queue"
TAGGED = ("op",)


class BrokenQueue:
    def __init__(self) -> None:
        self.operations: list[Action] = []

    def step(self, action: Action, /) -> None:
        self.operations.append(action)

    def observe(self) -> QuintValue:
        return 0


class ObservedQueue(BrokenQueue):
    @override
    def observe(self) -> QuintValue:
        ticks = sum(action.name == "Tick" for action in self.operations)
        return {"ticks": ticks, "done": 0}


class DifferentObservationQueue(ObservedQueue):
    @override
    def observe(self) -> QuintValue:
        ticks = sum(action.name == "Tick" for action in self.operations)
        if self.operations[-1].name == "Finish" and ticks < 2:
            return {"ticks": 99, "done": 9 + ticks}
        return super().observe()


def expression(action: Action, picks: dict[str, QuintValue]) -> str:
    match action.name.lower():
        case "init" | "reset":
            return "init"
        case "tick":
            return "tick"
        case "submit":
            job = action.arguments["job"]
            bonus = picks.get("bonus", 2)
            assert type(job) is int
            assert type(bonus) is int
            return f"submitJob({job}, {bonus})"
        case "finish":
            return "finish"
        case _:
            msg = f"unexpected action {action}"
            raise AssertionError(msg)


def wrong_choice(action: Action, picks: dict[str, QuintValue]) -> str:
    return expression(action, {**picks, "bonus": 3})


def quint_executable() -> str:
    quint = which("quint")
    if quint is None:
        pytest.skip("requires Quint 0.35.0 on PATH")
    return quint


def model(
    operation: Callable[[Action, dict[str, QuintValue]], str] = expression,
    backend: Backend = Backend.RUST,
) -> ShrinkModel:
    return ShrinkModel(
        MODEL, main=MAIN, operation=operation, quint=quint_executable(), backend=backend
    )


def queue_mismatch(
    tmp_path: Path,
    config: NamedTest | Simulation,
    *,
    action_path: tuple[str, ...] = TAGGED,
    backend: Backend = Backend.RUST,
    seed: int = 1,
) -> StateMismatchError:
    with pytest.raises(StateMismatchError) as caught:
        run(
            config,
            BrokenQueue,
            quint=quint_executable(),
            backend=backend,
            seed=seed,
            action_path=action_path,
            state_path=("done",),
            artifact_dir=tmp_path,
        )
    return caught.value


def assert_shortened(
    destination: Path, original: StateMismatchError, action_path: tuple[str, ...]
) -> None:
    with pytest.raises(StateMismatchError) as reduced:
        replay(destination, BrokenQueue, action_path=action_path, state_path=("done",))
    assert reduced.value.step_index == 2
    assert reduced.value.action == original.action
    assert reduced.value.expected == 9


def test_shrink_named_test_recomputes_expected_state_for_offline_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = queue_mismatch(
        tmp_path, NamedTest(MODEL, main=MAIN, test="failingTraceTest")
    )
    source = original.artifact_path
    assert source is not None
    original_bytes = source.read_bytes()
    assert original.expected == 11
    destination = tmp_path / "shrunk.itf.json"

    shrink(
        source,
        destination,
        BrokenQueue,
        model=model(),
        action_path=TAGGED,
        state_path=("done",),
    )

    assert source.read_bytes() == original_bytes
    assert len(loads(destination.read_bytes())["states"]) == 3
    monkeypatch.setenv("PATH", "")
    assert_shortened(destination, original, TAGGED)


def test_shrink_simulation_uses_mbt_operations(tmp_path: Path) -> None:
    backend = Backend.TYPESCRIPT
    original = queue_mismatch(
        tmp_path,
        Simulation(MODEL, main=MAIN, max_steps=4),
        action_path=(),
        backend=backend,
        seed=13,
    )
    source = original.artifact_path
    assert source is not None
    destination = tmp_path / "shrunk.itf.json"

    shrink(
        source,
        destination,
        BrokenQueue,
        model=model(backend=backend),
        state_path=("done",),
    )

    assert_shortened(destination, original, ())


def test_shrink_tagged_simulation_preserves_independent_picks(tmp_path: Path) -> None:
    original = queue_mismatch(tmp_path, Simulation(MODEL, main=MAIN, max_steps=4))
    source = original.artifact_path
    assert source is not None
    destination = tmp_path / "shrunk.itf.json"
    supplied_picks: list[dict[str, QuintValue]] = []

    def operation(action: Action, picks: dict[str, QuintValue]) -> str:
        supplied_picks.append(picks)
        return expression(action, picks)

    shrink(
        source,
        destination,
        BrokenQueue,
        model=model(operation),
        action_path=TAGGED,
        state_path=("done",),
    )

    assert supplied_picks[3] == {"job": 7, "bonus": 2}
    shortened = loads(destination.read_bytes())
    assert {"mbt::actionTaken", "mbt::nondetPicks"} <= set(shortened["vars"])
    assert (
        shortened["states"][1]["mbt::nondetPicks"]
        == (loads(source.read_bytes())["states"][3]["mbt::nondetPicks"])
    )
    assert_shortened(destination, original, TAGGED)


def test_shrink_keeps_prefix_when_choice_is_disabled(tmp_path: Path) -> None:
    original = queue_mismatch(
        tmp_path, NamedTest(MODEL, main=MAIN, test="failingTraceTest")
    )
    source = original.prefix_artifact_path
    assert source is not None
    destination = tmp_path / "shrunk.itf.json"

    shrink(
        source,
        destination,
        BrokenQueue,
        model=model(wrong_choice),
        action_path=TAGGED,
        state_path=("done",),
    )

    assert destination.read_bytes() == source.read_bytes()


def projected(state: QuintValue) -> QuintValue:
    assert isinstance(state, dict)
    return {"ticks": state["ticks"], "done": state["done"]}


COMPARISON = StateComparison(transform_expected=projected)


def observed_mismatch(tmp_path: Path, driver: Callable[[], ObservedQueue]) -> Path:
    with pytest.raises(StateMismatchError) as caught:
        run(
            NamedTest(MODEL, main=MAIN, test="failingTraceTest"),
            driver,
            quint=quint_executable(),
            seed=42,
            action_path=TAGGED,
            comparison=COMPARISON,
            artifact_dir=tmp_path,
        )
    result = caught.value.prefix_artifact_path
    assert result is not None
    return result


def fail_second_factory() -> Callable[[], ObservedQueue]:
    calls = 0

    def factory() -> ObservedQueue:
        nonlocal calls
        calls += 1
        if calls == 2:
            msg = "initialization failed for the first replayable candidate"
            raise RuntimeError(msg)
        return ObservedQueue()

    return factory


def test_shrink_rejects_driver_initialization_failure(tmp_path: Path) -> None:
    source = observed_mismatch(tmp_path, ObservedQueue)
    destination = tmp_path / "shrunk.itf.json"

    shrink(
        source,
        destination,
        fail_second_factory(),
        model=model(),
        action_path=TAGGED,
        comparison=COMPARISON,
    )

    with pytest.raises(StateMismatchError) as reduced:
        replay(destination, ObservedQueue, action_path=TAGGED, comparison=COMPARISON)
    assert reduced.value.expected == {"ticks": 1, "done": 10}


@contextmanager
def fail_shortest_candidate_exit() -> Generator[ObservedQueue]:
    driver = ObservedQueue()
    try:
        yield driver
    finally:
        if [action.name for action in driver.operations] == [
            "Reset",
            "Submit",
            "Finish",
        ]:
            msg = "shortest candidate cleanup failed"
            raise RuntimeError(msg)


def test_shrink_rejects_driver_cleanup_failure(tmp_path: Path) -> None:
    source = observed_mismatch(tmp_path, ObservedQueue)
    destination = tmp_path / "shrunk.itf.json"

    shrink(
        source,
        destination,
        driver_context=fail_shortest_candidate_exit,
        model=model(),
        action_path=TAGGED,
        comparison=COMPARISON,
    )

    with pytest.raises(StateMismatchError) as reduced:
        replay(destination, ObservedQueue, action_path=TAGGED, comparison=COMPARISON)
    assert reduced.value.expected == {"ticks": 1, "done": 10}


def test_shrink_rejects_mismatch_on_a_different_observation_field(
    tmp_path: Path,
) -> None:
    source = observed_mismatch(tmp_path, DifferentObservationQueue)
    destination = tmp_path / "shrunk.itf.json"

    shrink(
        source,
        destination,
        DifferentObservationQueue,
        model=model(),
        action_path=TAGGED,
        comparison=COMPARISON,
    )

    assert destination.read_bytes() == source.read_bytes()


def test_hypothesis_shrinks_seed_and_recomputes_a_subsequence(tmp_path: Path) -> None:
    target = tmp_path / "trace.itf.json"
    strategy = traces(
        model(),
        max_steps=4,
        seeds=st.integers(min_value=0, max_value=3),
        action_path=TAGGED,
    )

    def fails_at_finish(trace: Trace) -> bool:
        target.write_bytes(trace.itf)
        try:
            replay(target, BrokenQueue, action_path=TAGGED, state_path=("done",))
        except StateMismatchError as error:
            return error.action.name == "Finish"
        return False

    result = find(
        strategy,
        fails_at_finish,
        settings=settings(
            database=None,
            deadline=None,
            derandomize=True,
            max_examples=40,
            suppress_health_check=[HealthCheck.too_slow],
        ),
    )

    assert result.seed == 0
    assert result.retained_indices == (0, 1, 3)
    target.write_bytes(result.itf)
    with pytest.raises(StateMismatchError) as caught:
        replay(target, BrokenQueue, action_path=TAGGED, state_path=("done",))
    assert caught.value.step_index == 2
    assert caught.value.expected == 9
