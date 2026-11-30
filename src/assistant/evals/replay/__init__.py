"""The multi-turn replay suite: the measuring stick for the conversation core.

    uv run evals --replay --tier smoke|full

It drives the assistant through scripted multi-turn conversations exactly as a surface
would, and observes it only from outside, at two boundaries:

  1. what the surface receives  (driver.py — timestamped events and the visible answer)
  2. what crosses the wire      (wiretap.py — every request to the model server)

From those it reports three experience numbers, each with a sample count and an interval:

  R1  first response signal   how long until the first answer token or tool activity
  R2  follow-through          does it act when a request needs a tool, or only say so
  R3  holding the conversation   silent drops, cut-off answers, recall of early facts

and one number for whether what it said is true:

  R6  right look-up answers   on a scripted read turn, does the answer state the facts
                              the record holds (a look-up made with made-up arguments
                              is follow-through, and a wrong answer)

Nothing in the metrics knows how the backend is built, so the same instrument measures
the backend before and after it is rebuilt. The one place that knows about today's
`respond()` is today.py; when the surface contract changes, that file is what changes.

Layout
  wiretap.py      recording pass-through proxy for the model server
  driver.py       the surface boundary: Driver, TurnResult, SurfaceEvent
  today.py        the driver for today's backend (reproduces the GUI's glue)
  contract.py     the driver for the new turn loop (agent/engine.py): thread id in
  worker.py       subprocess entry point: one fresh process per thread run
  hermetic.py     frozen seed, scratch tree, worker environment, network guard
  webfixtures.py  recorded web search / page fixtures (no internet at run time)
  threads.py      scripted thread format, validation, label verification
  classify.py     deterministic reply classifier (no judge model)
  metrics.py      per-turn measures, aggregation, intervals
  serverlog.py    restarts, truncation, tokens re-read vs reused from the server log
  report.py       results JSON and the Markdown report
  suite.py        orchestration
  cli.py          the command line
"""
