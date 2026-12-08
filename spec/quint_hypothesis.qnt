/*
 * One draw of quint_connect.hypothesis.traces. Hypothesis supplies the seed
 * and positions. Quint supplies the seeded trace and evaluates non-prefix
 * candidates. The driver's verdict belongs to the surrounding property test.
 */
module quint_hypothesis {
  // One state identifier abstracts the complete state at an ITF position.
  // Operation, argument, and pick abstract the model's recorded inputs.
  type Step = { operation: int, argument: int, pick: int, state: int }
  type Evaluation = Disabled | Evaluated(List[Step]) | EvaluationError
  type Example = { seed: int, retained: List[int], states: List[Step] }
  type Result = Rejected | Produced(Example) | Failed
  type Draw = { seed: int, retained: List[int], evaluation: Evaluation }
  var input: Draw
  var result: Result

  pure def simulated(seed: int): List[Step] = {
    val init = { operation: 0, argument: 0, pick: 0, state: 0 }
    val tick = { operation: 1, argument: 0, pick: 0, state: 0 }
    val submit = { operation: 2, argument: 7, pick: 2, state: 0 }
    val finish = { operation: 3, argument: 0, pick: 0, state: 10 }
    if (seed == 0) List(init, submit, tick, finish, { ...submit, state: 10 })
    else List(init, tick, tick, submit, { ...finish, state: 11 })
  }

  pure def retainedIndices(source: List[Step], keep: Set[int]): List[int] =
    List(0, 1, 2, 3, 4).select(i => i < source.length() and (i == 0 or keep.contains(i)))

  pure def isPrefix(chosen: List[int]): bool =
    chosen.indices().forall(i => chosen.nth(i) == i)

  pure def inputsMatch(left: Step, right: Step): bool =
    left.operation == right.operation and left.argument == right.argument and left.pick == right.pick

  pure def preservesInputs(source: List[Step], positions: List[int], states: List[Step]): bool =
    if (positions.length() != states.length()) false
    else states.nth(0).state == source.nth(0).state and
      states.indices().forall(i => inputsMatch(states.nth(i), source.nth(positions.nth(i))))

  pure def materialize(source: List[Step], draw: Draw): Result = {
    val chosen = draw.retained
    pure def produce(states: List[Step]): Result =
      Produced({ seed: draw.seed, retained: chosen, states: states })
    if (isPrefix(chosen)) produce(source.slice(0, chosen.length()))
    else match draw.evaluation {
      | Disabled => Rejected
      | EvaluationError => Failed
      | Evaluated(states) =>
          if (preservesInputs(source, chosen, states)) produce(states) else Rejected
    }
  }

  pure def makeDraw(seed: int, keep: Set[int], evaluation: Evaluation): Draw =
    { seed: seed, retained: retainedIndices(simulated(seed), keep), evaluation: evaluation }

  pure def evaluations(seed: int, keep: Set[int]): Set[Evaluation] = {
    val source = simulated(seed)
    val retained = retainedIndices(source, keep)
    val modelStates = retained.foldl(List(), (steps, i) => steps.append(source.nth(i)))
    Set(
      Disabled, EvaluationError, Evaluated(modelStates),
      Evaluated(modelStates.replaceAt(0, { ...modelStates.nth(0), state: 99 })),
      Evaluated(List()),
    )
  }

  pure val finiteDraws = Set(0, 1).map(seed =>
    1.to(4).powerset().map(keep =>
      evaluations(seed, keep).map(evaluation => makeDraw(seed, keep, evaluation))
    ).flatten()
  ).flatten()

  action applyDraw(draw: Draw): bool =
    all { input' = draw, result' = materialize(simulated(draw.seed), draw) }

  action drawExample(seed: int, keep: Set[int], evaluation: Evaluation): bool =
    applyDraw(makeDraw(seed, keep, evaluation))

  action sample = {
    nondet draw = finiteDraws.oneOf()
    applyDraw(draw)
  }

  action init = sample
  action step = sample

  pure def preservesInitializationAndOperations(draw: Draw, outcome: Result): bool = match outcome {
    | Produced(trace) => {
        val source = simulated(draw.seed)
        trace.seed == draw.seed and trace.retained == draw.retained and
          trace.retained.nth(0) == 0 and
          trace.retained.indices().forall(i =>
            if (i == 0) true else trace.retained.nth(i - 1) < trace.retained.nth(i)) and
          preservesInputs(source, trace.retained, trace.states)
      }
    | _ => true
  }

  pure def honorsEvaluation(draw: Draw, outcome: Result): bool =
    if (isPrefix(draw.retained))
      outcome == Produced({
        seed: draw.seed, retained: draw.retained,
        states: simulated(draw.seed).slice(0, draw.retained.length()),
      })
    else match draw.evaluation {
      | Disabled => outcome == Rejected
      | EvaluationError => outcome == Failed
      | Evaluated(states) => match outcome {
          | Produced(trace) => trace.states == states
          | Rejected => not(preservesInputs(simulated(draw.seed), draw.retained, states))
          | Failed => false
        }
    }

  pure def safe(draw: Draw, outcome: Result): bool =
    preservesInitializationAndOperations(draw, outcome) and honorsEvaluation(draw, outcome)

  val safety = safe(input, result)
}
