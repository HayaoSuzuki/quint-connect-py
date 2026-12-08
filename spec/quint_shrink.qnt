// One shrink() call starts from a reproduced mismatch with successful cleanup.
// An operation ID is its position in the original ITF and fixes its arguments and picks.
module quint_shrink {
  type Operations = List[int]
  type ObservationFields = Set[List[str]]
  type Observation = { index: int, fields: ObservationFields, cleanupFailed: bool }
  type Outcome =
    | DisabledInQuint
    | InvalidCandidate
    | DriverFailed
    | ReplayPassed
    | Mismatch(Observation)
    | EvaluationFailed
  type Trial = { operations: Operations, outcome: Outcome }
  // Published is the selected result under successful final file I/O.
  type Result = Unpublished | Published(Operations)
  type Search = {
    prefix: Operations,
    best: Operations,
    baselineFields: ObservationFields,
    limit: int,
    width: int,
    cursor: int,
    trials: List[Trial],
  }

  var search: Search
  var previousRank: int

  pure def interiorLength(operations: Operations): int =
    if (operations.length() <= 2) 0 else operations.length() - 2

  pure def initial(mismatchIndex: int, baseline: ObservationFields, limit: int): Search = {
    val prefix = range(0, mismatchIndex + 1)
    {
      prefix: prefix,
      best: prefix,
      baselineFields: baseline,
      limit: limit,
      width: interiorLength(prefix),
      cursor: 1,
      trials: List(),
    }
  }

  action initialize(
    sourceLength: int, mismatchIndex: int, baseline: ObservationFields, limit: int
  ): bool = all {
    0 <= mismatchIndex and mismatchIndex < sourceLength,
    limit > 0,
    val s = initial(mismatchIndex, baseline, limit)
    all {
      search' = s,
      previousRank' = rank(s) + 1,
    },
  }

  action init = {
    nondet mismatchIndex = 0.to(7).oneOf()
    nondet limit = 1.to(16).oneOf()
    initialize(mismatchIndex + 2, mismatchIndex, Set(List("done")), limit)
  }

  pure def spanReady(s: Search): bool = s.cursor < s.best.length() - 1

  pure def candidate(s: Search): Operations = {
    val last = s.best.length() - 1
    val end = if (s.cursor + s.width < last) s.cursor + s.width else last
    s.best.slice(0, s.cursor).concat(s.best.slice(end, s.best.length()))
  }

  pure def advance(s: Search): Search = { ...s, cursor: s.cursor + s.width }

  pure def accepts(
    baseline: ObservationFields, operations: Operations, outcome: Outcome
  ): bool = match outcome {
    | Mismatch(observed) =>
        observed.index == operations.length() - 1 and
        observed.fields == baseline and not(observed.cleanupFailed)
    | _ => false
  }

  pure def wasRejected(s: Search, operations: Operations): bool =
    s.trials.indices().exists(i => {
      val trial = s.trials.nth(i)
      trial.operations == operations and not(accepts(s.baselineFields, operations, trial.outcome))
    })

  pure def aborted(s: Search): bool =
    if (s.trials.length() == 0) false
    else s.trials.nth(s.trials.length() - 1).outcome == EvaluationFailed

  pure def done(s: Search): bool =
    s.width == 0 or s.trials.length() == s.limit or aborted(s)

  pure def takeTrial(s: Search, operations: Operations, outcome: Outcome): Search = {
    val recorded = { ...s, trials: s.trials.append({ operations: operations, outcome: outcome }) }
    if (accepts(s.baselineFields, operations, outcome)) {
      ...recorded,
      best: operations,
      cursor: 1,
      width: interiorLength(operations),
    }
    else advance(recorded)
  }

  pure def narrow(s: Search): Search = {
    ...s,
    width: if (s.width == 1) 0 else (s.width + 1) / 2,
    cursor: 1,
  }

  // Use a bounded encoding of the lexicographic order on length, width and
  // remaining positions. The terminal states have rank zero.
  pure def rank(s: Search): int =
    if (done(s)) 0
    else {
      val base = s.prefix.length() + 1
      val positions = if (spanReady(s)) s.best.length() - 1 - s.cursor else 0
      (s.best.length() * base + s.width) * base + positions
    }

  val hasSpan = not(done(search)) and spanReady(search)
  val cachedCandidate = if (hasSpan) wasRejected(search, candidate(search)) else false

  action evaluate(outcome: Outcome): bool = all {
    hasSpan and not(cachedCandidate),
    search' = takeTrial(search, candidate(search), outcome),
    previousRank' = rank(search),
  }

  action skipRejection = all {
    cachedCandidate,
    search' = advance(search),
    previousRank' = rank(search),
  }

  action finishWidth = all {
    not(done(search)) and not(spanReady(search)),
    search' = narrow(search),
    previousRank' = rank(search),
  }

  action sampleEvaluation = all {
    hasSpan and not(cachedCandidate),
    val last = candidate(search).length() - 1
    nondet outcome = Set(
      DisabledInQuint, InvalidCandidate, DriverFailed, ReplayPassed, EvaluationFailed,
      Mismatch({ index: 0, fields: search.baselineFields, cleanupFailed: false }),
      Mismatch({ index: last, fields: Set(List("other")), cleanupFailed: false }),
      Mismatch({ index: last, fields: search.baselineFields, cleanupFailed: true }),
      Mismatch({ index: last, fields: search.baselineFields, cleanupFailed: false }),
    ).oneOf()
    evaluate(outcome),
  }

  action step = any { sampleEvaluation, skipRejection, finishWidth }

  val result = if (done(search) and not(aborted(search))) Published(search.best) else Unpublished

  pure def retainsEndpoints(prefix: Operations, operations: Operations): bool =
    operations.length() > 0 and
      operations.nth(0) == prefix.nth(0) and
      operations.nth(operations.length() - 1) == prefix.nth(prefix.length() - 1) and
      operations.indices().forall(i => {
        val position = operations.nth(i)
        prefix.indices().contains(position) and
          (if (i == 0) true else operations.nth(i - 1) < position)
      })

  val preservesOperations =
    retainsEndpoints(search.prefix, search.best) and
    search.trials.indices().forall(i =>
      retainsEndpoints(search.prefix, search.trials.nth(i).operations))

  val acceptsOnlySameFailure =
    search.best == search.prefix or
    search.trials.indices().exists(i => {
      val trial = search.trials.nth(i)
      trial.operations == search.best and accepts(search.baselineFields, search.best, trial.outcome)
    })

  val respectsBudget =
    search.trials.length() <= search.limit and
    search.trials.foldl(Set(), (seen, trial) => seen.union(Set(trial.operations))).size() ==
      search.trials.length()

  // Exhausting width one implies every remaining one-operation deletion was rejected.
  val exhaustionChecksEachOperation =
    if (search.width != 0) true
    else search.best.indices().filter(i => i > 0 and i < search.best.length() - 1).forall(i => {
      val shortened = search.best.slice(0, i).concat(search.best.slice(i + 1, search.best.length()))
      wasRejected(search, shortened)
    })

  val makesProgress = 0 <= rank(search) and rank(search) < previousRank
  val safety = preservesOperations and acceptsOnlySameFailure and respectsBudget and
    exhaustionChecksEachOperation and makesProgress

  val foundReduction = search.best != search.prefix
  val narrowed = search.width > 0 and search.width < interiorLength(search.best)
  val budgetSpent = search.trials.length() == search.limit
  val evaluationAborted = aborted(search)
}
