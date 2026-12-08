"""Hypothesis strategies for Quint simulation traces."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from hypothesis import reject
from hypothesis import strategies as st

from . import ShrinkModel, Simulation, _native, _run_request
from ._shrink import _QuintTest

__all__ = ["Trace", "traces"]


@dataclass(frozen=True, slots=True)
class Trace:
    """A generated ITF and the indices of its operations in the seeded simulation."""

    seed: int
    retained_indices: tuple[int, ...]
    itf: bytes = field(repr=False)


def traces(  # noqa: PLR0913 - Simulation and action selection are keyword-only.
    model: ShrinkModel,
    *,
    max_steps: int,
    seeds: st.SearchStrategy[int] | None = None,
    init: str | None = None,
    step: str | None = None,
    action_path: Sequence[str] = (),
) -> st.SearchStrategy[Trace]:
    """Draw a seed and an executable subsequence of the corresponding simulation.

    Initialization is always retained. Quint evaluates non-prefix candidates
    using the model's deterministic operation mapping.
    """
    config = Simulation(
        model.spec, main=model.main, init=init, step=step, max_steps=max_steps
    )
    seed_strategy = (
        st.integers(min_value=0, max_value=2**64 - 1) if seeds is None else seeds
    )
    selector = tuple(action_path)

    @st.composite
    def draw_trace(draw: st.DrawFn) -> Trace:
        seed = draw(seed_strategy)
        if seed is None:
            message = "seeds must draw unsigned 64-bit integers"
            raise TypeError(message)
        source = _native.simulate(
            _run_request(config, model.quint, seed, model.backend)
        )
        operations = _native.trace_operations(source, selector)
        if operations is None:
            message = "could not read operations from simulated ITF"
            raise ValueError(message)

        last = len(operations) - 1
        # Each draw can shrink to zero to delete just that operation.
        # Favor keeping operations on longer traces during exploration.
        keep = st.integers(min_value=0, max_value=last).map(bool)
        retained = (0, *(index for index in range(1, last + 1) if draw(keep)))
        if len(retained) == len(operations):
            return Trace(seed, retained, source)
        if retained[-1] == len(retained) - 1:
            candidate = _native.trace_prefix(source, retained[-1])
        else:
            expressions = [model.operation(*operations[index]) for index in retained]
            with TemporaryDirectory(prefix="quint-shrink-") as directory:
                candidate = _QuintTest(model, Path(directory)).evaluate(expressions)
            if candidate is not None:
                candidate = _native.prepare_candidate(
                    source, candidate, retained, selector
                )
        if candidate is None:
            reject()
        return Trace(seed, retained, candidate)

    return draw_trace()
