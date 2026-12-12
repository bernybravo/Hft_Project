# Project notes

Running log of decisions, findings and open questions. The README's design section will be built from this.

## Decisions

| Decision | Why |
|---|---|
| Exchange: **Coinbase** (Advanced Trade WebSocket) | `level2` messages carry `sequence_num`, which fits the gap-detection plan. Kraken v2 uses a CRC32 checksum of the top 10 levels instead (possible stretch goal: checks the book itself, not just lost messages). |
| No API key / JWT for market data | `level2` and `heartbeats` are public. No secrets in the repo. |
| **Python** for feed + recording, **C++** for everything after (book, strategy, risk, execution sim, metrics) | Splitting at the start means data crosses the language boundary once. No bindings needed. Reinforces Python, builds C++ skills. |
| Live/replay seam = a stream of normalized messages | C++ reads "the next message" and doesn't know if it's live (piped from Python) or replay (read from file). Same code path in both modes. |
| Event time drives logic; wall-clock time only measures | Deterministic replay. Engine never calls the system clock to make decisions. |
| Fixed-point integer prices and sizes (planned) | Floats are inexact and can differ across CPUs/compilers. Goal: replay gives identical results on x86 Linux and ARM macOS. |
| Feed stale → strategy must not trade | Heartbeats give liveness. Ties into risk / kill switch. |
| **Python does the exchange gap check**, forwards only what C++ uses | Python is the only side that sees every message (heartbeats and subscriptions also consume `sequence_num`). On a gap, Python sends C++ a **reset** event. |
| Python pipeline order: **receive → record raw → check sequence → normalize → forward to C++** | Recording holds everything the exchange sent, so bugs in filtering or gap detection can be replayed and found. |
| Two sequence numbers: Coinbase `sequence_num` (per connection, resets on reconnect) + our **internal sequence** (never resets) | Coinbase's detects loss between exchange and us; ours detects loss or reordering inside our system (recording file, Python → C++ pipe). |
| Reconnect = book invalid | Updates during the downtime are gone for good. Rebuild from the fresh snapshot sent on subscribe. |
| Gap on a connection → reset **every** book on it | A gap says *that* a message is missing, not what it was. (Alternative: one connection per product, to isolate problems.) |
| Target Linux + macOS, not Windows | The two machines in use. |
| Build: CMake (planned) | Cross-platform C++ standard. |
| GPU not used in the pipeline | Per-message, latency-bound work: transfer cost to the GPU exceeds the work itself. Real low-latency firms use CPU/FPGA. GPU only for possible research-side stretch goals. |
| Docker: deferred, "after core works" bonus | Useful to package a reproducible replay demo; adds noise to latency on macOS. |
| Timeline: flexible | Original 4-week plan is a guide for ordering, not deadlines. |

## Setup and workflow

- Repo lives on the NAS while writing code; switch machines freely.
- **Build output stays local** (e.g. `cmake -S <nas repo> -B ~/builds/hft`), never on the NAS. Keeps builds fast and Mac/PC binaries separate.
- **Benchmarks run from a local clone** of a specific commit (`git clone /Volumes/NAS/Code/HFT_Project ~/hft_bench`). Record the commit hash with results. Publish latency numbers from the Arch Linux PC.
- Conda env: `hft_project`, created separately on each machine (not in the repo).
- Recordings: `recordings/` inside the repo, git-ignored (keep folder with `.gitkeep`). Programs take the recording path as an argument. Replay loads the file into memory before processing so NAS I/O doesn't pollute measurements.
- **Never run `git clean -x`** in this repo: it deletes ignored files, including recordings.
- One machine at a time. If git complains about `.git/index.lock`, check nothing else runs git, then delete it.
- NAS + git quirks: `git config --global --add safe.directory <path>` per machine; `git config core.fileMode false` if every file shows as modified.
- Commits use the GitHub noreply email.

## Findings: Coinbase `level2` feed

From the exploration script (`main.py`), ETH-USD:

- Endpoint: `wss://advanced-trade-ws.coinbase.com`. Subscribe message names one `channel` (to confirm: send a separate subscribe for `heartbeats`).
- Need `max_size=None` in `websockets.connect`: the snapshot is several MB, over the 1 MB default.
- Message structure is nested: **message** (`channel`, `timestamp`, `sequence_num`) → **events[]** (`type`, `product_id`) → **updates[]** (`side`, `event_time`, `price_level`, `new_quantity`). One message can change several price levels.
- First book message is `type: "snapshot"`, then `type: "update"`.
- Prices and quantities are **strings** (`"1453.82"`, `"2.00623356"`): exact decimals, no float rounding.
- `new_quantity` is the **new total** at that price, not a delta. `"0"` means remove the level.
- `side` is `"bid"` / `"offer"` (Kraken says "ask") → normalize in Python.
- Two timestamps: message `timestamp` (ns precision) and per-update `event_time` (µs precision), ~25 ms apart in one sample. Plus our own receive time, which isn't in the message.
- Not every message is book data (non-`l2_data` channels appear in the stream).

## Open questions

- [x] Is `sequence_num` per connection or per channel? → **Per connection.** One counter starting at 0, +1 for every message received, across all channels (`l2_data`, `heartbeats`, `subscriptions`). Verified: 362 messages, seq 0–361, no gaps.
- [ ] Which non-book messages appear, and where in the sequence?
- [x] How does `heartbeat_counter` behave? → Heartbeat every 1 s, counter +1 each time, but it **doesn't start at 0** (e.g. 289299). Likely seconds since that Coinbase server started (`current_time` shows Go's monotonic `m=+289299.27`). Would change on reconnect to another server. **Decision: Python does not check it**; `sequence_num` already detects lost heartbeats. Heartbeats are for **liveness**. (Still in the raw recording if ever needed.)
- [x] Stale feed vs reset? → **Reset when you know the book is wrong; pause when you don't know.** Gap or reconnect → reset + wait for snapshot. Silence → STALE: stop trading, keep the book; resume if messages return with no gap. Book states: `WAITING_FOR_SNAPSHOT` → `LIVE` ⇄ `STALE`.
- [x] Time-based decisions in replay → Python writes them as **status records** (e.g. stale / live again), so replay reproduces them exactly instead of recomputing from timing.
- [x] Thresholds → **soft = 2 s** of silence: STALE, stop trading. **Hard = 7 s**: reconnect → reset. Starting values; tune from real data (make them config, not hard-coded).
- [x] What do `timestamp` and `event_time` each mean? Which of the three times drives replay? → `event_time` = when the change happened in Coinbase's matching engine; `timestamp` = when Coinbase **sent** the message (both Coinbase's clock). **Our receive time drives the replay clock**: it's the earliest moment the strategy could know (using `event_time` would let the strategy "see the future"). Store all three: receive (clock), `timestamp` (feed lag trend), `event_time` (analysis). Clocks aren't synced with Coinbase → lag numbers show trends, not exact delay.
- [x] Which Python clock for receive time? → **Anchored monotonic**: at session start take `offset = time_ns() - monotonic_ns()`, then `receive_ns = monotonic_ns() + offset`. Looks like wall-clock time (comparable with Coinbase) but never jumps backwards. Re-anchor each session (e.g. on reconnect) and record the anchor in the file.
- [x] If one message updates several levels, can the strategy ever see the book "halfway"? → **No, by design.** Single-threaded engine: apply the whole message, then the strategy looks. Python sends **fixed-size records, one per price change**; every record carries the Coinbase message it came from, its own internal sequence number, and an **end-of-batch flag** (set on the last record of each message). The strategy looks only after a record with the flag. Chosen over "one variable-size batch event" because it mirrors real exchange feeds (e.g. CME's end-of-event indicator) and gives practice with fixed-size binary records in C++. Cost: header fields repeated in every record. Updates applied in order: across messages by sequence, within a message in the listed order.
- [ ] Execution sim: fills must be checked against the book **when the order arrives** (decision time + simulated latency), not when the strategy decided.
- [x] Fixed-point scale → **per product**, fetched from Coinbase's public product endpoint (`/api/v3/brokerage/market/products/{id}`: `quote_increment` / `price_increment`, `base_increment`) when a product is first used. ETH-USD and BTC-USD: price 0.01 (×100, cents), size 0.00000001 (×1e8). If the request fails, don't trade that product.
- [x] Integer width → **64-bit** for price and size (25 ETH at 1e8 scale already overflows 32-bit). Watch **price × size** (PnL, notional): can approach the 64-bit limit; design PnL math with overflow in mind.
- [x] Value the scale can't represent (too many decimals) → **fatal for that product: kill switch + alert, no automatic retry.** A reset wouldn't fix it (the snapshot has the same problem). Principle: when retrying can't fix the cause, stop and alert.
- [x] String → integer conversion → Python's **`decimal` module**, never through `float` (`float("1453.82") * 100` = 145381.99999…). The "is it an exact multiple of the step?" check doubles as the too-many-decimals check.
- [x] Where are the scales stored so replay uses the scale that applied at recording time? → As a **product definition record** in the record stream, wherever it becomes true (session start, re-fetch after reconnect, product added). Not a separate file, not a fixed header. Principle: **everything C++ knows must arrive through the stream of records** (scales, clock anchor, status), so replay is self-contained.
- [x] Recording format → **two files per session**: `raw` (everything received, exactly as received: the source of truth for debugging Python) + `records` (the fixed-size binary records Python sent C++). **Replay = C++ reads the records file directly**: fully deterministic, no Python, clean C++ benchmarks. Raw file allows re-running a fixed normalizer offline and comparing.
- [x] Raw file line format → `<raw line number><TAB><receive time><TAB><source><TAB><raw message>`. Message untouched. Split on the first **three** tabs only (compact JSON from Coinbase has no raw tabs/newlines). **Line number written in every line** (decided 2026-12-11): a `grep` result still shows its number, damage in the middle doesn't shift later numbers, and the file can check itself (+1 per line, like the internal sequence). Costs a few characters per line.
- [x] Raw file sources → a **source tag** on each line (e.g. `ws` / `rest`). **Whole REST response saved raw**; only the needed fields go into the product definition record (same raw vs normalized split as the WebSocket).
- [x] Linking records → raw: Coinbase `sequence_num` resets per connection, so it's ambiguous within a session after a reconnect. → Each raw line gets its own **raw line number** (never resets in the session), and every record carries the line number of the raw message it came from.
- [x] Session layout → **one folder per session**, e.g. `recordings/2026-12-08T20-51-13Z_ETH-USD/` with `raw` + `records` files inside. UTC, sortable, no `:` in names.
- [x] Crash mid-write → on replay: (1) records file size not a multiple of record size → ignore the partial last record; (2) drop trailing records after the last **end-of-batch** flag (never apply half a batch); (3) raw file: ignore a last line without a newline. Warn, then replay everything complete. Safe because it's at the **end**: the book stops at a state that really existed. **Damage in the middle** (internal sequence jumps) is different → stop replay with an error.
- [ ] Gap check per connection or per product (if subscribing to several products)?
- [ ] A message that fails to parse = a lost message → treat as a gap, not "skip and continue".

## Record layout (draft)

Fixed size. **Top part** is the same for every record; **bottom part**'s meaning depends on the record type (C++: struct + union).

Top (every record):
- record type
- internal sequence number (never resets)
- raw line number (raw message it came from; 0 = generated by Python, e.g. status)
- receive time (anchored ns; drives the replay clock)
- product id (number assigned by **Python**; 0 = all products / none)
- end-of-batch flag (on every type: the system is consistent only after a record with it set)

Bottom, by type:
- `PRODUCT_DEFINITION`: name (fixed max length), price scale, size scale
- `CLOCK_ANCHOR`: wall-clock ns, monotonic ns
- `RESET`: reason code, detail A, detail B
- `BOOK_LEVEL`: side, price, quantity, Coinbase `timestamp`, `event_time` (snapshots = `RESET` + `BOOK_LEVEL`s; no separate snapshot type)
- `STATUS`: new state (`LIVE`, `STALE`, `HALTED`), reason code, detail A, detail B

`HALTED` = the kill switch: trading stopped for that product (or all, product id 0) and it **never resumes by itself**; a person must restart. A `RESET` can't be used for this: the next snapshot would make the book `LIVE` again.

Reasons are **codes + two numbers** (text doesn't fit a fixed-size record). The free space exists anyway: `BOOK_LEVEL` is the largest type and sets the record size. New codes can be added without changing the layout.

| Record | Reason code | Detail A | Detail B |
|---|---|---|---|
| `RESET` | `SESSION_START` | — | — |
| `RESET` | `SEQUENCE_GAP` | expected seq | received seq |
| `RESET` | `RECONNECT` | reconnect count | — |
| `STATUS: STALE` | `SILENCE` | silence ms | — |
| `STATUS: LIVE` | `RESUMED` | silence ms | — |
| `STATUS: HALTED` | `UNREPRESENTABLE_VALUE` | raw line number | — |

**Records vs logs:** records never change with a debug/verbose mode (fixed size, determinism). Verbose output goes to **logs**, written off the hot path. Plus a **record dump tool** that prints any records file in readable form (like `jq` for our binary format).

### Field sizes (decided 2026-12-11)

**Every record = 64 bytes = one CPU cache line** (the CPU reads memory in 64-byte chunks; one record = one chunk). Top = 32 bytes, bottom = 32 bytes.

Rules: **times, prices and amounts are signed** (`int64_t`: subtraction can go negative: lag, spread, PnL); **counters and ids are unsigned**. Big fields first to avoid padding. **Padding is always a named `reserved` field written as zero** (hidden padding holds garbage → files differ byte by byte → breaks determinism and the Python ↔ C++ agreement).

Top part (32 bytes):

| Bytes | Field | Type |
|---|---|---|
| 0–7 | internal sequence | `uint64_t` |
| 8–15 | raw line number | `uint64_t` |
| 16–23 | receive time (ns since 1970) | `int64_t` |
| 24–25 | product id | `uint16_t` |
| 26 | record type | `uint8_t` |
| 27 | flags (bit 0 = end of batch; bits 1–7 free) | `uint8_t` |
| 28–31 | reserved (0) | 4 bytes |

`BOOK_LEVEL` bottom (32 bytes):

| Bytes | Field | Type |
|---|---|---|
| 32–39 | price (scaled) | `int64_t` |
| 40–47 | quantity (scaled) | `int64_t` |
| 48–51 | Coinbase `timestamp` − receive time, in µs | `int32_t` |
| 52–55 | `event_time` − receive time, in µs | `int32_t` |
| 56 | side (0 = bid, 1 = ask) | `uint8_t` |
| 57–63 | reserved (0) | 7 bytes |

Coinbase times stored as **µs differences from receive time** to fit one cache line (±35 min range; `timestamp` loses sub-µs precision). Side is its own field, not a flag bit: the top part means the same on every record.

**Byte order: little-endian, stated explicitly** (decided 2026-12-11). Both machines are little-endian, but the format says so instead of relying on luck. Python: always `struct` format strings starting with `<` (little-endian, standard sizes, **no automatic padding**; reserved bytes written explicitly with `x`). Checks: Python `struct.calcsize(fmt) == 64`; C++ `static_assert(sizeof(Record) == 64)`, `static_assert` on field offsets, and `static_assert(std::endian::native == std::endian::little)` (C++20).

`PRODUCT_DEFINITION` bottom:

| Bytes | Field | Type |
|---|---|---|
| 32–35 | price scale | `uint32_t` |
| 36–39 | size scale | `uint32_t` |
| 40–55 | name, zero-padded | `char[16]` |
| 56–63 | reserved (0) | 8 bytes |

Name longer than 16 characters → Python refuses it (error), never truncates (two names could collide). Tip: convert the unsigned scales to signed before multiplying with signed prices.

`CLOCK_ANCHOR` bottom:

| Bytes | Field | Type |
|---|---|---|
| 32–39 | wall-clock ns | `int64_t` |
| 40–47 | monotonic ns | `int64_t` |
| 48–63 | reserved (0) | 16 bytes |

`RESET` and `STATUS` bottom (same shape):

| Bytes | Field | Type |
|---|---|---|
| 32–39 | detail A (−1 = unused) | `int64_t` |
| 40–47 | detail B (−1 = unused) | `int64_t` |
| 48–49 | reason code | `uint16_t` |
| 50 | new state (`STATUS` only: 0 = live, 1 = stale, 2 = halted) | `uint8_t` |
| 51–63 | reserved (0) | 13 bytes |

## Live transport (decided 2026-12-11)

**Python → C++ through a pipe**: `python feed.py | ./engine`. Python writes 64-byte records to standard output; C++ reads standard input live and a file in replay, so the reading code is almost identical. Backpressure for free: if C++ falls behind, Python's writes wait. No new technology.

Shared memory was considered and rejected **for Python → C++**: a ring buffer needs the record written *before* the index is published. x86 keeps writes in order, but ARM (M1) may reorder them, and Python has no atomics or memory barriers to prevent it → rare half-read records, mostly on the Mac.

## Later (after the core works)

- **Shared-memory SPSC ring buffer between C++ processes**: C++ engine (hot path) → C++ logger/metrics writer. Logging off the hot path, real atomics and memory ordering, 64-byte records = cache-line slots.
- **C extension experiment**: Python → C++ over shared memory using a small C extension that does the ordered writes, to compare with the pipe.

- Docker image for a reproducible replay demo.
- FIX: express simulated orders and fills as FIX messages (new order, execution report) to learn the protocol. Not needed now: orders never leave the machine.

## Next

**Design phase complete (2026-12-11).** Build order, each step ending with something that works:

1. Python recorder: connect, subscribe, anchored receive time, session folder, raw file with line numbers, sequence check, stale/reconnect.
2. Python normalizer + records writer: product definition (REST), clock anchor, 64-byte records, RESET/STATUS, kill switch. Python dump tool. Tests start here.
3. C++ setup: CMake, record struct with `static_assert`s, reader for stdin and file, C++ dump tool matching the Python one.
4. C++ order book + state machine, with tests (gaps, stale, halted, truncated file).
5. Strategy, risk, execution simulator, PnL.
6. Latency per stage (p50/p99), README with design decisions.
