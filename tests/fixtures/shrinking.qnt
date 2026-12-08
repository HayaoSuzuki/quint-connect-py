module shrink::queue {
  type Operation = Reset | Tick | Submit({ job: int }) | Finish
  var op: Operation
  var ticks: int
  var pending: int
  var done: int
  pure val jobs = Set(7)
  pure val bonuses = Set(2)

  action init = all { op' = Reset, ticks' = 0, pending' = 0, done' = 0 }
  action tick = all {
    op' = Tick, ticks' = ticks + 1, pending' = pending, done' = done,
  }
  action submitJob(job: int, bonus: int): bool = all {
    pending == 0, job.in(jobs), bonus.in(bonuses),
    op' = Submit({ job: job }), ticks' = ticks, pending' = job + bonus, done' = done,
  }
  action submit =
    nondet job = jobs.oneOf()
    nondet bonus = bonuses.oneOf()
    submitJob(job, bonus)
  action finish = all {
    pending > 0,
    op' = Finish, ticks' = ticks, pending' = 0, done' = pending + ticks,
  }

  action step = any { tick, submit, finish }
  run failingTraceTest = init.then(tick).then(tick).then(submitJob(7, 2)).then(finish)
}
