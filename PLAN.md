# Build plan

What to build in each step, how to know it's done, and what to watch out for. The *why* behind every decision is in `notes.md`; the visual version is the design page.

Each step ends with something that works. Tick boxes as you go.

## Suggested repo layout

Names are suggestions; change them if you prefer.

```
HFT_Project/
├── feed/            Python: recorder, normalizer, records writer
├── engine/          C++: CMake project (book, strategy, risk, execution sim, metrics)
├── tools/           dump tools, re-normalizer, small scripts
├── tests/           Python tests (C++ tests live under engine/)
├── exploration_scripts/  main.py, test.py (old exploration scripts)
├── recordings/      git-ignored, one folder per session
├── notes.md         decisions and why
├── PLAN.md          this file
└── README.md        written in step 6
```

---

## Step 1 · Python recorder

**Goal:** a recorder you can leave running that writes a correct raw file and survives disconnects.

**Done when:**
- It runs for 30+ minutes and the raw file's line numbers go up by exactly 1 with no gaps.
- `sequence_num` has no gaps within each connection (check with `awk` or a small script).
- Turning Wi-Fi off for ~10 s produces: stale after 2 s, reconnect after 7 s, recording continues in the same session with line numbers still counting up.
- Ctrl+C leaves a clean file (last line complete).

**Tasks:**
- [ ] 1.1 Setup: create the folders, move `main.py`/`test.py` to `exploration_scripts/`, add a dependencies file (`requirements.txt` or `environment.yml`).
- [ ] 1.2 Config in one place: product list, recordings path, soft/hard thresholds (2 s / 7 s). No hard-coded values in the logic.
- [ ] 1.3 Clock: take the anchor (`time_ns() - monotonic_ns()`) and a function that returns `monotonic_ns() + offset`.
- [ ] 1.4 Session folder: `recordings/<UTC start time>_<product>/` (e.g. `2026-12-11T18-30-00Z_ETH-USD`), no `:` in names.
- [ ] 1.5 Fetch the product details over REST and write the **full raw response** as a `rest` line.
- [ ] 1.6 Connect (`max_size=None`), subscribe to `level2` and `heartbeats` (one subscribe message each).
- [ ] 1.7 Raw writer: `line number ⇥ receive time ⇥ source ⇥ message`, one line per message, file opened once. Decide a flush policy (e.g. every N lines or every X ms) instead of flushing every line.
- [ ] 1.8 Sequence check: remember the last `sequence_num`; a jump = gap → log it and re-subscribe (RESET records come in step 2).
- [ ] 1.9 Liveness: no message for 2 s → stale (log it); 7 s → reconnect. Use asyncio timeouts.
- [ ] 1.10 Reconnect loop: new connection, **re-anchor**, reset the sequence tracking, subscribe again. Same session folder, raw line numbers keep counting.
- [ ] 1.11 Clean shutdown on Ctrl+C.

**Learn along the way:** asyncio tasks, `asyncio.timeout` / `wait_for`, async context managers, where exceptions are raised (remember the exploration script).

**Watch out for:**
- Record **before** any processing (receive → record raw → check → …).
- Don't `print` every message: the terminal is slow (slow consumer).
- The receive time is taken the moment the message arrives, before anything else.
- After a reconnect, Coinbase's `sequence_num` starts at 0 again; your raw line numbers don't.

---

## Step 2 · Python records

**Goal:** Python turns raw messages into 64-byte records, writes the records file and sends records to standard output.

**Done when:**
- A Python dump tool prints any records file in readable words.
- **Determinism check:** re-normalizing a raw file offline produces a records file **byte-for-byte identical** to the one written live.
- Tests pass.

**Tasks:**
- [ ] 2.1 Record format: one `struct` format string per type (top + bottom), all starting with `<`, reserved bytes as `x`. Assert `struct.calcsize(fmt) == 64` for each.
- [ ] 2.2 Constants: record types, reason codes, status states, flag bits (Python `enum`).
- [ ] 2.3 Fixed-point conversion with `decimal`: string → Decimal → × scale → must be a whole number, otherwise raise an error (→ HALTED). Never through `float`.
- [ ] 2.4 Product registry: assign product ids from 1; build PRODUCT_DEFINITION from the REST response; name ≤ 16 characters, zero-padded, longer names refused.
- [ ] 2.5 Normalizer: an `l2_data` message → BOOK_LEVEL records; end-of-batch flag only on the last one; snapshot → RESET + BOOK_LEVELs in **one** batch; `offer` → ask; Coinbase times → µs differences from receive time (check they fit `int32`).
- [ ] 2.6 Control records: CLOCK_ANCHOR (session start, every reconnect), RESET (session start, gap, reconnect), STATUS (stale, live, halted) with reason codes and details.
- [ ] 2.7 Records writer: internal sequence (+1 per record, never resets), raw line number in every record (0 if Python made it), write to the records file **and** `sys.stdout.buffer` (binary, for the pipe).
- [ ] 2.8 Dump tool: reads a records file, prints one line per record; handles a truncated last record and a half-finished last batch with a warning; stops with an error on a sequence jump in the middle.
- [ ] 2.9 Re-normalizer: reads a raw file, runs the same normalizer, writes a records file. Used for the determinism check and to make test files.
- [ ] 2.10 Tests (`pytest`, or `unittest` from the standard library): format sizes, conversions (`"1453.82"`, `"0"`, too many decimals), snapshot → RESET + levels with the right flags, gap → RESET with expected/received, name too long, time difference out of range, truncated file.

**Learn along the way:** `struct`, `decimal`, `enum`, binary files, writing tests.

**Watch out for:**
- Everything C++ will know must be a record (scales, anchor, status). Nothing on the side.
- Re-normalizing must not use the current time or anything random, or the determinism check fails.
- Python decides product ids, and the same raw file must always produce the same ids.

---

## Step 3 · C++ setup and reader

**Goal:** a C++ program that reads records from a pipe or a file and prints exactly what the Python dump tool prints.

**Done when:**
- `python feed/... | ./engine --dump` and `./engine --replay <records file> --dump` produce the same output as the Python dump tool (compare with `diff`).
- It builds on both machines from the same source, with the build folder on the local disk.

**Tasks:**
- [ ] 3.1 CMake project in `engine/`, C++20, warnings on (`-Wall -Wextra`), build folder outside the NAS (`cmake -S engine -B ~/builds/hft`).
- [ ] 3.2 Test framework (GoogleTest or Catch2, pulled in by CMake). Decide which before starting.
- [ ] 3.3 Record struct: top part + a `union` for the bottom parts. `static_assert` the size (64), the offset of every field, and `std::endian::native == std::endian::little`.
- [ ] 3.4 Reader: reads 64 bytes at a time from standard input or a file; checks the internal sequence; trims a truncated tail and a half-finished last batch (with a warning); stops on damage in the middle.
- [ ] 3.5 Replay mode loads the whole records file into memory before processing.
- [ ] 3.6 C++ dump output identical to the Python dump tool.
- [ ] 3.7 Tests for the reader: good file, truncated file, half batch at the end, sequence jump in the middle.

**Learn along the way:** CMake, `struct`/`union`, `static_assert`, `offsetof`, binary I/O, fixed-width integer types.

**Watch out for:**
- Binary mode for files and standard input.
- Never read a field from the wrong part of the union: check the record type first.

---

## Step 4 · Order book

**Before starting:** design session on the book's data structure (sorted map vs sorted vector vs array indexed by price), with cache behaviour in mind.

**Goal:** a correct book per product with the state machine, live and in replay.

**Done when:** replaying a recording gives a sensible book at every point, and all the tests below pass.

**Tasks:**
- [ ] 4.1 Book per product: apply a BOOK_LEVEL (set the amount at a price; 0 removes the level).
- [ ] 4.2 State machine per product: WAITING_FOR_SNAPSHOT → LIVE ⇄ STALE, any → HALTED; product id 0 = all products.
- [ ] 4.3 Batches: the book is only "consistent" after a record with the end flag.
- [ ] 4.4 Queries: best bid, best ask, spread, depth at the top N levels.
- [ ] 4.5 Sanity check: a crossed book (best bid ≥ best ask) after a complete batch = something's wrong → log it.
- [ ] 4.6 Tests: snapshot, update, remove level, gap → reset, stale → live, halted stays halted, half batch never visible, replay twice → identical book.

---

## Step 5 · Strategy, risk, execution simulator, PnL

**Before starting:** design session on the strategy (book imbalance or simple market maker), risk limits, the latency and fee model, and PnL maths (watch `int64` overflow on price × quantity).

**Goal:** the engine paper-trades on recordings and reports PnL.

**Done when:** replaying the same file twice, and on both machines, gives **identical** trades and PnL.

**Tasks:**
- [ ] 5.1 Strategy: runs only after an end-of-batch record, only when the book is LIVE.
- [ ] 5.2 Risk: position limits, max order size, kill switch; nothing passes unless LIVE.
- [ ] 5.3 Execution simulator: order arrives at decision time + simulated latency; filled against the book **at arrival**; fees.
- [ ] 5.4 Position and PnL in fixed-point integers.
- [ ] 5.5 Tests, including cross-machine determinism.

---

## Step 6 · Measure and explain

**Before starting:** design session on where to timestamp each stage and how to collect and report latencies without slowing the hot path.

**Goal:** latency numbers you can defend, and a README an interviewer can read in five minutes.

**Tasks:**
- [ ] 6.1 Timestamp each stage with a monotonic clock (C++ `steady_clock`); wall-clock time stays out of decisions.
- [ ] 6.2 Collect into a histogram; report p50 and p99, never averages.
- [ ] 6.3 Benchmark protocol: local clone, Arch PC, commit hash recorded, replay loaded into memory first.
- [ ] 6.4 README: what it is, how to run it, design decisions with reasons (from `notes.md`), latency results with hardware, honest limits (the Python feed isn't low-latency).

---

## After the core works

- Shared-memory SPSC ring buffer: C++ engine → C++ logger/metrics writer.
- C extension to try Python → C++ over shared memory.
- Kraken as a second exchange (checksum validation).
- Docker image for a one-command replay demo.
- FIX messages for simulated orders and fills.
