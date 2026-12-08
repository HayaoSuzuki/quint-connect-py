module quint_shrink_test {
  import quint_shrink.* from "./quint_shrink"

  pure val observedFields = Set(List("done"))
  pure def mismatchAt(index: int): Outcome =
    Mismatch({ index: index, fields: observedFields, cleanupFailed: false })

  run initialMismatchPublishesOneStateTest =
    initialize(4, 0, observedFields, 10).expect(
      result == Published(List(0)) and search.trials == List() and safety)

  run ignoresOperationsAfterFirstMismatchTest =
    initialize(7, 4, observedFields, 10).expect(
      search.best == List(0, 1, 2, 3, 4) and search.width == 3 and safety)

  run adoptsDeletionWithMatchingFinalMismatchTest =
    initialize(5, 4, observedFields, 10)
      .then(evaluate(mismatchAt(1)))
      .expect(result == Published(List(0, 4)) and search.trials.length() == 1 and safety)

  run scansShortLastBlockAtNarrowerWidthTest =
    initialize(5, 4, observedFields, 10)
      .then(evaluate(DisabledInQuint))
      .then(finishWidth)
      .then(evaluate(DisabledInQuint))
      .expect(search.width == 2 and candidate(search) == List(0, 1, 2, 4) and safety)

  run reusesRejectionAfterRestartWithoutSpendingBudgetTest =
    initialize(5, 4, observedFields, 3)
      .then(evaluate(DisabledInQuint))
      .then(finishWidth)
      .then(evaluate(mismatchAt(2)))
      .then(skipRejection)
      .expect(search.best == List(0, 3, 4) and search.trials.length() == 2 and
        search.width == 1 and search.cursor == 2 and safety)

  run disabledQuintOperationIsRejectedTest =
    initialize(3, 2, observedFields, 1)
      .then(evaluate(DisabledInQuint))
      .expect(result == Published(List(0, 1, 2)) and safety)

  run invalidCandidateIsRejectedTest =
    initialize(3, 2, observedFields, 1)
      .then(evaluate(InvalidCandidate))
      .expect(result == Published(List(0, 1, 2)) and safety)

  run driverFailureIsRejectedTest =
    initialize(3, 2, observedFields, 1)
      .then(evaluate(DriverFailed))
      .expect(result == Published(List(0, 1, 2)) and safety)

  run passingReplayIsRejectedTest =
    initialize(3, 2, observedFields, 1)
      .then(evaluate(ReplayPassed))
      .expect(result == Published(List(0, 1, 2)) and safety)

  run mismatchBeforeLastOperationIsRejectedTest =
    initialize(3, 2, observedFields, 1)
      .then(evaluate(mismatchAt(0)))
      .expect(result == Published(List(0, 1, 2)) and safety)

  run mismatchOnDifferentFieldsIsRejectedTest =
    initialize(3, 2, observedFields, 1)
      .then(evaluate(Mismatch({ index: 1, fields: Set(List("ticks")), cleanupFailed: false })))
      .expect(result == Published(List(0, 1, 2)) and safety)

  run mismatchWithFailedCleanupIsRejectedTest =
    initialize(3, 2, observedFields, 1)
      .then(evaluate(Mismatch({ index: 1, fields: observedFields, cleanupFailed: true })))
      .expect(result == Published(List(0, 1, 2)) and safety)

  run reachingBudgetPublishesBestAcceptedTraceTest =
    initialize(5, 4, observedFields, 2)
      .then(evaluate(DisabledInQuint))
      .then(finishWidth)
      .then(evaluate(mismatchAt(2)))
      .expect(result == Published(List(0, 3, 4)) and search.trials.length() == 2 and safety)

  run exhaustedWidthOneChecksEveryRemovableOperationTest =
    initialize(4, 3, observedFields, 10)
      .then(evaluate(DisabledInQuint))
      .then(finishWidth)
      .then(evaluate(ReplayPassed))
      .then(evaluate(ReplayPassed))
      .then(finishWidth)
      .expect(result == Published(List(0, 1, 2, 3)) and search.width == 0 and
        search.trials.length() == 3 and safety)

  run evaluationErrorAbortsPublicationTest =
    initialize(6, 5, observedFields, 10)
      .then(evaluate(DisabledInQuint))
      .then(finishWidth)
      .then(evaluate(mismatchAt(3)))
      .then(skipRejection)
      .then(finishWidth)
      .then(evaluate(EvaluationFailed))
      .expect(result == Unpublished and evaluationAborted and
        search.best == List(0, 3, 4, 5) and safety)
}
