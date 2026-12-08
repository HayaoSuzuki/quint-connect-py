module quint_hypothesis_test {
  import quint_hypothesis.* from "./quint_hypothesis"

  run prefixDropsTheLastOperationTest =
    drawExample(0, Set(1, 2, 3), EvaluationError).expect(
      result == Produced({
        seed: 0, retained: List(0, 1, 2, 3), states: simulated(0).slice(0, 4),
      }) and safety)

  run subsequenceUsesRecomputedStatesTest = {
    val source = simulated(0)
    val evaluated = List(source.nth(0), source.nth(1), { ...source.nth(3), state: 9 })
    drawExample(0, Set(1, 3), Evaluated(evaluated)).expect(
      result == Produced({ seed: 0, retained: List(0, 1, 3), states: evaluated }) and safety)
  }

  run disabledSubsequenceIsRejectedTest =
    drawExample(0, Set(3), Disabled).expect(result == Rejected and safety)

  run inconsistentOperationIsRejectedTest = {
    val source = simulated(0)
    val evaluated = List(source.nth(0), { ...source.nth(1), argument: 9 }, source.nth(3))
    drawExample(0, Set(1, 3), Evaluated(evaluated)).expect(result == Rejected and safety)
  }

  run evaluationErrorIsReportedTest =
    drawExample(1, Set(4), EvaluationError).expect(result == Failed and safety)

  run checksEveryBoundedDrawTest =
    init.expect(finiteDraws.size() == 160 and
      finiteDraws.forall(draw => safe(draw, materialize(simulated(draw.seed), draw))))
}
