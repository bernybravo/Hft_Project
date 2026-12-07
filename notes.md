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
| Target Linux + macOS, not Windows | The two machines in use. |
| Build: CMake (planned) | Cross-platform C++ standard. |
| GPU not used in the pipeline | Per-message, latency-bound work: transfer cost to the GPU exceeds the work itself. Real low-latency firms use CPU/FPGA. GPU only for possible research-side stretch goals. |
| Docker: deferred, "after core works" bonus | Useful to package a reproducible replay demo; adds noise to latency on macOS. |
| Timeline: flexible | Original 4-week plan is a guide for ordering, not deadlines. |

## Setup and workflow

- Repo lives on the NAS while writing code; switch machines freely.
- **Build output stays local** (e.g. `cmake -S <nas repo> -B ~/builds/hft`), never on the NAS. Keeps builds fast and Mac/PC binaries separate.
- **Benchmarks run from a local clone** of a specific commit (`git clone /Volumes/NAS-1/Code/HFT_Project ~/hft_bench`). Record the commit hash with results. Publish latency numbers from the Arch Linux PC.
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

- [ ] Is `sequence_num` per connection or per channel? (Check once `heartbeats` is subscribed.)
- [ ] Which non-book messages appear, and where in the sequence?
- [ ] How does `heartbeat_counter` behave?
- [ ] What do `timestamp` and `event_time` each mean? Which of the three times drives replay?
- [ ] If one message updates several levels, can the strategy ever see the book "halfway"?
- [ ] Fixed-point scale for price and quantity: per product? Where does Coinbase publish tick sizes?
- [ ] Gap check per connection or per product (if subscribing to several products)?
- [ ] A message that fails to parse = a lost message → treat as a gap, not "skip and continue".

## Next

1. Add `heartbeats` subscription to `main.py`, answer the open questions with `jq`.
2. Design the event model (the Python → C++ contract).
3. Design the recording format.
