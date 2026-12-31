<h1 align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="assets/daymark-memory-mobile.svg">
    <img src="assets/daymark-memory.svg" width="100%" alt="Daymark Memory. Time-aware memory for personal agents. London to Paris. Python 3.11+, SQLite, MIT.">
  </picture>
</h1>

<p align="center">
  <a href="#quickstart"><picture><source media="(min-width: 650px) and (max-width: 900px)" srcset="assets/nav/quickstart.svg 0.72x"><img src="assets/nav/quickstart.svg" alt="Quickstart"></picture></a>
  <a href="#hermes-and-openclaw"><picture><source media="(min-width: 650px) and (max-width: 900px)" srcset="assets/nav/hermes-and-openclaw.svg 0.72x"><img src="assets/nav/hermes-and-openclaw.svg" alt="Hermes &amp; OpenClaw"></picture></a>
  <a href="#architecture"><picture><source media="(min-width: 650px) and (max-width: 900px)" srcset="assets/nav/architecture.svg 0.72x"><img src="assets/nav/architecture.svg" alt="Architecture"></picture></a>
  <a href="#unit-tests"><picture><source media="(min-width: 650px) and (max-width: 900px)" srcset="assets/nav/unit-tests.svg 0.72x"><img src="assets/nav/unit-tests.svg" alt="Tests"></picture></a>
  <a href="#benchmarks"><picture><source media="(min-width: 650px) and (max-width: 900px)" srcset="assets/nav/benchmarks.svg 0.72x"><img src="assets/nav/benchmarks.svg" alt="Benchmarks"></picture></a>
  <a href="#token-efficiency"><picture><source media="(min-width: 650px) and (max-width: 900px)" srcset="assets/nav/token-efficiency.svg 0.72x"><img src="assets/nav/token-efficiency.svg" alt="Token use"></picture></a>
</p>

**Daymark Memory** stores facts in SQLite with two dates — **when they took effect** and **when the agent learned them**.

Alice moved from London to Paris on Tuesday. She told her agent on Friday.

> **Where did Alice live on Wednesday?**<br>
> Asked on Wednesday → **London**<br>
> Asked after Friday’s update → **Paris**

## <img src="assets/nav/quickstart-icon.svg" width="36" height="28" align="absmiddle" alt="">Quickstart

Using an agent? [Install the Hermes or OpenClaw plugin](#hermes-and-openclaw). For a Python app, run these commands from the repository root with Python 3.11+.

```bash
python3 -m venv .venv-daymark
. .venv-daymark/bin/activate
python -m pip install .
```

**Try the two dates.** Keep the question fixed on Wednesday (`as_of`) and change what the agent knows (`known_at`).

```python
from contextlib import closing
from datetime import UTC, datetime
from daymark_memory import Key, Layer, Memory

def march(day):
    return datetime(2025, 3, day, tzinfo=UTC)

now = march(3)  # Monday
with closing(Memory(":memory:", "alice", clock=lambda: now)) as memory:
    city = Key(Layer.FACT, "city")
    memory.remember(city, "London", source="chat-1", confirmed=True)

    now = march(7)  # Friday
    memory.remember(city, "Paris", at=march(4), source="chat-2", confirmed=True)

    for cutoff in (march(5), march(7)):
        facts = memory.prepare([city], as_of=march(5), known_at=cutoff)
        print(facts[0].value)  # London, then Paris
```

The example runs in memory. Use a private file path in place of `:memory:` to keep records across sessions. The core SDK needs only the Python standard library at runtime.

## <img src="assets/nav/hermes-and-openclaw-icon.svg" width="36" height="28" align="absmiddle" alt="">Hermes and OpenClaw

The plugins add `daymark_search` and `daymark_read` alongside native memory. Both agents can read the same private profile. They do not import chats or save new memories automatically.

### Install

Use a POSIX shell, Python 3.11+ with `venv` and the selected host CLI on your `PATH`. Run the installer from the repository root as the agent’s user. For an existing database, follow the [database binding guide](AGENTS.md#use-an-existing-daymark-database) instead.

Install **both plugins** in a new profile with one command.

```bash
sh install.sh both
```

For **Hermes only**, use `sh install.sh hermes`. For **OpenClaw only**, use `sh install.sh openclaw`. Restart the session or gateway after installation.

### Verify a lookup

Save one fact to the new profile from your terminal.

```bash
printf '%s' 'My preferred train seat is by the window.' | \
  "$HOME/.daymark/runtime/bin/daymark" remember seat --confirm
```

Ask in a private **Hermes CLI or TUI** session, or as the owner of **OpenClaw’s main agent** (`--local --agent main`).

> Use daymark_search to find my preferred train seat. Verify it with daymark_read.

Check for both calls in the tool history and **window** in the answer.

[Run diagnostics](AGENTS.md#try-a-lookup) · [Troubleshoot access](AGENTS.md#host-checks-and-limits) · [Remove or upgrade](AGENTS.md#remove-or-upgrade)

## <img src="assets/nav/architecture-icon.svg" width="36" height="28" align="absmiddle" alt="">Architecture

The agent chooses when to look something up. The host controls access. Daymark returns dated evidence from three kinds of records.

<picture>
  <source media="(max-width: 600px)" srcset="assets/sdk-architecture-mobile.svg">
  <img src="assets/sdk-architecture.svg" width="100%" alt="The agent searches or reads through MemoryTools. The host scopes access to SQLite facts, progress and workflows. ReadTurn returns dated evidence and keeps audit IDs with the host.">
</picture>

- **Facts** keep earlier versions when a correction arrives late, as in Alice’s move.
- **Progress** distinguishes a day with zero activity from a day with no entry.
- **Workflows** let agents reuse verified steps while the relevant preferences and tool versions still match.

**Building another agent?** Expose `memory_search` and `memory_read` with [MemoryTools](src/daymark_memory/tools.py). Use [ReadTurn](src/daymark_memory/read_turn.py) to assemble evidence. The host approves writes and deletions separately. [Integration guide](AGENTS.md#agent-integration)

> **Privacy** · Use a separate profile for each person. SQLite files and backups are unencrypted by default. Tool results can reach the model provider and host logs.

## <img src="assets/nav/unit-tests-icon.svg" width="36" height="28" align="absmiddle" alt="">Unit tests

After installing the package, run the offline suite from the repository root. It uses synthetic data and requires no model API key.

```bash
python -B -m unittest discover -s tests
```

<picture>
  <source media="(max-width: 600px)" srcset="assets/unit-tests-mobile.svg">
  <img src="assets/unit-tests.svg" width="100%" alt="All 163 tests passed with Node.js. Storage and memory 37, retrieval and excerpts 40, tools and evidence 67, integrations 19.">
</picture>

On Linux with Python 3.12 and Node.js, **163 tests passed**. Without Node.js, 162 passed and the OpenClaw runtime test was skipped.

[Test code](tests/) · [Development checks](AGENTS.md#development)

## <img src="assets/nav/benchmarks-icon.svg" width="36" height="28" align="absmiddle" alt="">Benchmarks

[Retrieval](#retrieval-on-public-datasets) · [End-to-end accuracy](#end-to-end-answers-on-longmemeval-s) · [Token efficiency](#token-efficiency)

### Retrieval on public datasets

Can one search find **every required source**? All@K counts a question only when all labeled sources appear in the first K results. Each backend received the original question.

<picture>
  <source media="(max-width: 600px)" srcset="assets/public-mobile.svg">
  <img src="assets/public.svg" width="100%" alt="Daymark, Hermes and OpenClaw trigram on 470 answerable LongMemEval-S questions scored 86.60%, 78.30% and 78.09% at five. On 1,536 LoCoMo questions they scored 48.63%, 37.63% and 39.84% at three.">
</picture>

[Protocol and breakdown](https://github.com/dzhdada12123/pm240-benchmark/blob/main/BENCHMARK.md#public-retrieval) · [Retrieval CSV](https://github.com/dzhdada12123/pm240-benchmark/blob/main/benchmarks/components/retrieval.csv)

### End-to-end answers on LongMemEval-S

With DeepSeek Flash, switching from native search to Daymark yielded **83 more correct answers in Hermes** and **87 more in OpenClaw**. Each run covered all 500 questions, including 30 that required abstaining. Missing answers scored zero.

<picture>
  <source media="(max-width: 600px)" srcset="assets/longmem-s-mobile.svg">
  <img src="assets/longmem-s.svg" width="100%" alt="Hermes accuracy rose from 66.0% to 82.6%, up 16.6 percentage points. OpenClaw rose from 63.2% to 80.6%, up 17.4 points.">
</picture>

Both agents answered 28 more multi-session questions correctly. Applying preferences remained the hardest task.

> **Evaluation scope** · We compared retrieval and excerpt selection together using read-only research adapters. We graded answers locally on data used during retrieval development. The installable plugins have separate integration tests.

[Results by question type](https://github.com/dzhdada12123/pm240-benchmark/blob/main/BENCHMARK.md#correct-answers-by-question-type) · [Setup and grading](https://github.com/dzhdada12123/pm240-benchmark/blob/main/BENCHMARK.md#agent-setup-and-grading) · [Agent results CSV](https://github.com/dzhdada12123/pm240-benchmark/blob/main/benchmarks/agents/longmem-s.csv)

## <img src="assets/nav/token-efficiency-icon.svg" width="36" height="28" align="absmiddle" alt="">Token efficiency

In the same runs, Daymark used **13.3% fewer tokens per question in Hermes** and **11.1% fewer in OpenClaw**.

<picture>
  <source media="(max-width: 600px)" srcset="assets/tokens-mobile.svg">
  <img src="assets/tokens.svg" width="100%" alt="Mean tokens per question fell from 18,314 to 15,878 across 484 complete Hermes pairs and from 16,130 to 14,342 across 485 complete OpenClaw pairs.">
</picture>

Each average includes input, repeated context, tool definitions and output across all requests. We included a question only if both runs reported complete usage. [Token accounting](https://github.com/dzhdada12123/pm240-benchmark/blob/main/BENCHMARK.md#token-use-and-sensitivity-checks)

**SDK tip** · Once the host verifies that the evidence is sufficient, [`try_final_messages`](AGENTS.md#token-efficiency) can prepare a shorter final request without repeated tool definitions. If it returns `None`, continue the tool loop. The comparison above did not isolate this optimization.

## Contributing

[Development and agent guide](AGENTS.md) · [Open an issue](https://github.com/dzhdada12123/daymark-memory/issues) · [Source code](src/daymark_memory/)

## License

Daymark Memory and both plugins use the [MIT License](LICENSE). Third-party frameworks and benchmark datasets retain their own licenses.

<p align="center">
  <a href="#quickstart">Back to quickstart ↑</a>
</p>
