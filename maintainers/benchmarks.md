# Benchmarks

```bash
uv run --extra bench pytest benchmarks --benchmark-only
uv run --extra bench pytest benchmarks --benchmark-json=benchmark.json
```

The second command also runs the scaling guards; CI uploads its JSON as a trend artifact.

## What is measured

- `test_dispatch_benchmarks.py`: send, edit and history dispatch, and an empty `Env`
  starting and stopping. Each round rebuilds the world (`iterations=1`); fixture setup is
  excluded. History starts with 200 messages and reads the newest 50.
- `test_simulation_benchmarks.py`: a command and reply, local TCP I/O beside six live
  views (20 exchanges before the reply), callback bursts beside parked timers, repeated
  settling of live views, and staggered callbacks. Each includes setup, outputs and
  shutdown. The last three are stress tests, not typical use.
- `test_perf_guards.py`: catastrophe guards with a generous absolute budget, comparing
  sends in channels of 100 and 10,000 messages. They don't prove that everything is fast.

## Comparing two versions

- Freeze each source tree and its dependencies, and check which tree each worker imports,
  especially with editable installs.
- Use equivalent seeded worlds, reset between samples, and compare completed outputs.
- Measure import, setup, steady operations and teardown separately, plus whole scenarios.
- Report wall time (`perf_counter()`) and CPU (`process_time()`) separately; discord.py's
  monotonic clock may be simulated.
- Interleave batches on one machine, keep raw samples and report uncertainty. Small
  differences on shared runners prove nothing.
- Profile and measure allocations in separate runs. cProfile's cumulative times overlap.
- Include small worlds, writes, deletes and memory, not only large reads.

`benchmarks/simulation_attribution.py` runs randomized forward and reverse batches in fresh
processes: plain and rich sends and edits, reply chains, parked listeners and cursor
search. Give it frozen source directories containing `src/simcord` and a new output
directory:

```bash
uv run python benchmarks/simulation_attribution.py \
  --original /path/to/original --before /path/to/before --output /path/to/new-directory
```

`--candidate` defaults to this checkout. `--smoke` runs a small check. `--instrument
allocation` and `--instrument profile` are separate runs. Output records source hashes,
dependencies, batch order and outputs. Search timings cover Python navigation only, not an
HTTP request or a Preview snapshot.
