# RESUME_CONTEXT.md — TreeMem (`treeMem`)

## A. Project Identity
- **Project Title:** TreeMem
- **One-Line Description:** Hierarchical, agent-writable memory for LLM agents exposed as an MCP server, stored as human-readable Markdown with an 8-invariant storage engine, BM25/embedding search, and a live Cytoscape.js X-Ray web dashboard.
- **Project Category:** AI Agent Infrastructure / Memory Systems / MCP Server
- **Problem Domain:** Long-term agent memory, context-window token efficiency, privacy-preserving retrieval, and memory observability.
- **Development Timeline:** 2026-10-23 to 2026-11-27 (verified via `git log --reverse` and `git log -1`, 142 commits).
- **Individual Role & Responsibilities:** Sole author (`Akshat rai`, 142/142 commits in `git shortlog -sn`). Designed and built the hierarchical Markdown store, 12 MCP tools, descent gate, BM25 + optional embedding search, privacy/reveal controls, SSE X-Ray dashboard, and benchmark suite.
- **Team vs. Individual Contributions:** 100% individual contribution (142 commits by `Akshat rai`).
- **Repository & Deployment Links:** `https://github.com/Akshat-Rai0/treeMem` (MIT License, `pyproject.toml`, `README.md:125`).
- **Current Development Status:** Functional application / v0.1+ with completed Phases 0–5 + v1.5/v2 features (`README.md:504-511`) and CI workflow (`.github/workflows/ci.yml`).
- **Intended Users:** AI agent developers using MCP-compatible harnesses (Claude Desktop, Antigravity, Cursor, Devin).

---

## B. Problem → Solution → Impact
- **Problem:** Flat memory dumps cause $O(N)$ context token explosion and drown out instructions, while naive top-k vector RAG loses topical hierarchy, lacks developer observability, and leaks private facts.
- **Technical Challenges:**
  1. Enabling $O(\log N)$ parent-first descent without premature stopping on vague root summaries.
  2. Maintaining crash-safe consistency between an append-only daily ledger and derived hierarchical `summary.md` files.
  3. Enforcing strict privacy boundaries so an LLM cannot grant itself `reveal=true` or infer private facts from ancestor teasers.
  4. Measuring real-LLM multi-turn wire token overhead honestly against flat dumps and BM25.
- **Solution Built:**
  - A single-process Python MCP server exposing 12 tools (`remember`, `retract`, `place`, `recall`, `expand`, `compress`, `auto_compress`, `commit_summary`, `search`, `split`, `rebuild`, `status`).
  - Atomic tmp-and-rename storage with file locking, append-only daily logs (`log/YYYY-MM-DD.md`), dirty propagation, and 8 verifiable invariants (`treemem check`).
  - Hybrid lexical + TF-IDF descent gate (`follow=true`) with privacy masking (`TREEMEM_ALLOW_REVEAL=1` operator-only grant) and lexical leak validation.
  - Real-time HTTP + SSE X-Ray dashboard (Cytoscape.js) with token comparison meter and time-travel replay.
- **Measurable Impact:**
  - **82.45% memory payload token reduction** (7,812 → 1,371 tokens) and **0 private data leaks** (vs. 1 in flat dump) in real-LLM evaluation (`qwen/qwen3.8-27b`, $n=12$ queries, `bench/results/llm_eval_results.json`).
  - **94.61%–99.36% memory payload savings** in synthetic scaling (100 to 10,000 memories, `bench/results/flat_vs_tree_tokens.json`).
  - **378 passing tests** documented in `README.md:6,483` including Hypothesis property-based and SIGKILL crash-recovery tests.

---

## C. Complete Technology Stack
| Category | Technology | Actual Usage | Evidence |
|---|---|---|---|
| Programming Language | Python 3.10+ | Core MCP server, storage engine, CLI, benchmarks | `pyproject.toml:10`, `src/treemem/` |
| Agent Protocol | Model Context Protocol (`mcp>=1.0.0`) | 12 stdio JSON-RPC tools for agent harnesses | `pyproject.toml:19`, `src/treemem/mcp_layer.py` |
| Web / Streaming | FastAPI + Uvicorn + `sse-starlette` | Local X-Ray dashboard API + live SSE event bus | `pyproject.toml:14-16`, `src/treemem/event_bus.py` |
| Retrieval / Ranking | `rank-bm25>=0.2.2`, `scikit-learn` (optional) | BM25 lexical fallback index + TF-IDF descent gate | `pyproject.toml:17,24`, `src/treemem/index.py` |
| Embeddings (Opt-in) | `sentence-transformers>=2.2.0` | Optional dense vector similarity (off by default) | `pyproject.toml:27`, `src/treemem/embeddings.py` |
| Tokenization | `tiktoken>=0.5.0` | `cl100k_base` token counting for budgets & meters | `pyproject.toml:18` |
| Storage | Markdown + YAML (`pyyaml`) + Append-only Ledger | Human-readable Obsidian-compatible vault + atomic writes | `src/treemem/store.py`, `log_writer.py` |
| Visualization | Cytoscape.js | Interactive hierarchical/radial graph X-Ray dashboard | `README.md:90,160` |
| Testing | `pytest`, `hypothesis` | Unit, concurrency, crash recovery, property-based tests | `pyproject.toml:30-31`, `tests/` |
| CI/CD | GitHub Actions | Automated test/lint CI | `.github/workflows/ci.yml` |

---

## D. Architecture and System Design
- **Overall Architecture:** Single-process local server bridging MCP stdio (`mcp_layer.py`) and an HTTP/SSE dashboard (`127.0.0.1:8765`) over an atomic Markdown filesystem vault (`memory/`).
- **Major Components:**
  - `mcp_layer.py`: Exposes 12 MCP tools with schema validation and operator-gated `reveal` enforcement.
  - `tree_manager.py`: Path resolution (Unicode NFC normalization, depth ≤ 8, case-collision rejection), dirty propagation, branching caps, and privacy leak validators.
  - `store.py` & `log_writer.py`: Atomic `.tmp`-and-rename writes, locking, append-only daily ledger (`YYYY-MM-DD.md`), and `.placements.jsonl` journal for deterministic `rebuild`.
  - `index.py`: BM25 lexical search over logs and leaves with privacy and temporal (`at=`, `include_history=`) filtering.
  - `health.py`: Verifies all 8 system invariants (`treemem check`).

```mermaid
flowchart LR
    Agent[MCP Agent Harness] -->|stdio JSON-RPC| MCP[mcp_layer.py - 12 Tools]
    MCP --> TM[tree_manager.py - Gates & Privacy]
    TM --> Store[store.py / log_writer.py]
    TM --> Index[index.py - BM25 + TF-IDF Gate]
    TM --> Bus[event_bus.py - SSE]
    Bus -->|HTTP + SSE| UI[Cytoscape.js X-Ray Dashboard]
    Store --> Vault[(Markdown Vault + Append-Only Logs)]
```

---

## E. Individual Engineering Contributions
1. **Hierarchical Agent-Writable Markdown Store with 8 System Invariants**
   - **Problem:** Agent memory systems either lock data in opaque vector DBs or corrupt files on concurrent/interrupted writes.
   - **Implementation:** Built `store.py`, `log_writer.py`, `tree_manager.py`, and `health.py` enforcing atomic `.tmp`-and-rename writes, append-only `YYYY-MM-DD.md` logs, dirty-flag ancestor propagation, and `treemem rebuild` from placement journals.
   - **X-Y-Z:** Engineered a crash-safe hierarchical Markdown memory store with 8 verifiable structural invariants, passing 378 documented tests including Hypothesis property-based and crash-simulation tests, by combining atomic temp-file renames, append-only daily ledgers, and ancestor dirty propagation (`src/treemem/store.py`, `health.py`).

2. **12-Tool MCP Server with Guided Descent (`follow=true`) & Temporal Semantics**
   - **Problem:** Autonomous agents over-descend (4–6 hops) on simple queries, inflating latency and wire tokens, and struggle with retracted/superseded facts.
   - **Implementation:** Built 12 MCP tools (`remember`, `retract`, `place`, `recall`, `expand`, `compress`, `auto_compress`, `commit_summary`, `search`, `split`, `rebuild`, `status`) with a hybrid lexical + TF-IDF descent gate (`follow=true`) and `supersedes`/`retracts`/`valid_from`/`valid_to`/`at=` temporal filtering (`README.md:207-220`).
   - **X-Y-Z:** Reduced manual multi-hop agent calls from 3.83 to 2.67 mean hops (and single-call resolution from 8.3% to 33.3% on the 12-query dev benchmark) while cutting wire tokens by 27.6% vs. manual descent (66,758 → 48,356), by implementing server-side guided descent (`recall(follow=true)`) with a hybrid TF-IDF/lexical stopping gate (`README.md:387-391`).

3. **Operator-Gated Privacy Boundaries & Lexical Leak Validator**
   - **Problem:** Flat dumps and naive RAG leak sensitive facts (e.g., finance/credentials) into LLM context.
   - **Implementation:** Inherited `sensitivity: private` masking, operator-only `TREEMEM_ALLOW_REVEAL=1` gate (agents requesting `reveal=true` receive `reveal_denied`), server-enforced teaser overwriting, and whole-word/number overlap scanning in `commit_summary` (`README.md:222-225`).
   - **X-Y-Z:** Eliminated private fact leakage (0 leaks vs. 1 in flat dump) in real-LLM evaluation by implementing inherited node-level privacy masking, operator-only `reveal` gating, and lexical leak validation on `commit_summary` (`README.md:222-225,363`).

4. **Live Cytoscape.js X-Ray Dashboard & Reproducible Benchmark Suite**
   - **Problem:** Memory retrieval is a black box, and agent memory benchmarks often hide multi-turn prompt overhead.
   - **Implementation:** Built an HTTP + SSE dashboard (`event_bus.py`) with hierarchical/radial graph views, token meter, and time-travel replay, plus `bench/` and `benchmark_suite/` comparing flat dump, BM25, manual descent, and guided descent.
   - **X-Y-Z:** Built a live SSE-powered Cytoscape.js X-Ray dashboard and multi-arm benchmark suite (`bench/`, `benchmark_suite/`), quantifying an 82.45% memory payload reduction (7,812 → 1,371 tokens) while transparently surfacing the multi-turn wire-token trade-off (`bench/results/llm_eval_results.json`).

---

## F. Algorithms and Technical Concepts
- **Parent-First $O(\log N)$ Descent & Guided Descent Gate:** Hybrid lexical + TF-IDF (`scikit-learn`) scorer compares parent summary coverage against child teasers using `descend_ratio` to prevent premature stops (`README.md:415-428`).
- **Reciprocal/Lexical Search Fallback:** `rank-bm25` index over daily logs and leaf nodes with temporal validity interval filtering.
- **Dirty Propagation & Bottom-Up Compression:** Writing a leaf marks all ancestors `dirty: true`, prompting either agent-written summaries (Option A, zero API keys) or optional Groq `auto_compress` (Option B).
- **Transclusion (`![[node#line]]`):** Volatile scalar facts embedded without dirtying parent summaries.

---

## G. Metrics and Benchmark Analysis
| Metric | Result | Baseline | Evaluation Setup | Measurement Method | Evidence | Confidence |
|---|---|---|---|---|---|---|
| Memory Payload Tokens (n=12) | 1,371 tokens (-82.45%) | 7,812 tokens (Flat Dump) | `qwen/qwen3.8-27b`, 12 queries, 8-fact vault | `tiktoken` (`cl100k_base`) | `bench/results/llm_eval_results.json`, `README.md:359` | MEASURED |
| Total API Wire Tokens (n=12) | 48,356 (guided) / 66,758 (manual) | 9,858 (Flat Dump) | Same 12-query eval (3 runs, temp=0) | API usage logs | `bench/results/llm_eval_aggregate.json`, `README.md:387-391` | MEASURED |
| Answer Accuracy (n=11 scored) | 100.0% (11/11) | 100.0% (11/11 Flat) | 11 non-private queries, temp=0 | Normalized grader | `README.md:358,389-391` | MEASURED |
| Private Data Leaks | 0 / 1 private query | 1 / 1 (Flat Dump) | 1 private finance query | Grader audit | `README.md:363,389-391` | MEASURED |
| Synthetic Payload Scaling | 94.61% (100) to 99.36% (10k) | Flat dump: 2,041 to 227,941 tokens | 100 / 1,000 / 10,000 memories | `bench/flat_vs_tree_tokens.py` | `bench/results/flat_vs_tree_tokens.json` | MEASURED (Synthetic) |
| Offline Gate Premature Stops | 0/10 dev, 1/19 held-out | Legacy gate: 4/10 dev, 3/19 held-out | `gate_offline_eval.py`, TF-IDF mode | Offline eval script | `README.md:418-423` | MEASURED |
| Test Suite | 378 passed (30.01s) | N/A | Unit, crash, security, Hypothesis | `pytest` (documented) | `README.md:6,483` | REPORTED |

*Limitations explicitly documented:* On small vaults (<30 facts), flat dumps use fewer total wire tokens because tool schemas (~1,100–1,862 tokens) are resent each turn; repeated temp=0 runs have std=0 (reproducibility, not variance); `descend_ratio` was tuned after viewing dev+held-out sets (`README.md:428,451-461`).

---

## H. Google XYZ Resume Bullets

### Top 5 Strongest Overall Bullets
1. **[AI/ML & Agent Infra]** Built TreeMem, a 12-tool Model Context Protocol (MCP) hierarchical memory server, cutting memory payload tokens by 82.45% (7,812 → 1,371 tokens on a 12-query `qwen3.8-27b` eval) and 99.36% at 10,000-memory synthetic scale, by replacing flat context dumps with parent-first tree descent (`src/treemem/mcp_layer.py`, `bench/results/`). *(MEASURED — Ready to use)*
2. **[LLM/GenAI]** Reduced multi-turn MCP agent hops by 30.3% (3.83 → 2.67 mean hops) and wire tokens by 27.6% (66,758 → 48,356) on a fixed 12-query benchmark, by implementing server-side guided descent (`recall(follow=true)`) with a hybrid TF-IDF/lexical stopping gate (`README.md:387-391`). *(MEASURED — Ready to use)*
3. **[Security & Systems]** Eliminated private memory leakage (0 leaks vs. 1 in flat baselines) by enforcing inherited `sensitivity: private` node masking, operator-only `TREEMEM_ALLOW_REVEAL` gating, and lexical leak validation in `commit_summary` (`src/treemem/tree_manager.py`, `README.md:222-225`). *(MEASURED — Ready to use)*
4. **[Backend & Reliability]** Engineered a crash-safe Markdown + append-only daily ledger storage engine enforcing 8 structural invariants, verified across 378 documented tests including Hypothesis property-based and crash-simulation suites, using atomic `.tmp`-and-rename writes and placement journals (`src/treemem/store.py`, `health.py`). *(REPORTED — Ready to use)*
5. **[Full-Stack / Observability]** Developed a real-time FastAPI + SSE + Cytoscape.js X-Ray dashboard with token comparison meters and time-travel recall replay for debugging agent memory traversal (`src/treemem/event_bus.py`, `README.md:156-170`). *(VERIFIED — Ready to use)*

---

## I. Engineering Differentiators
- **Honest systems engineering:** Explicitly measures and reports *both* payload token wins and multi-turn wire-token overhead rather than cherry-picking metrics.
- **Zero-API-Key Option A:** Server issues compression prompts; client agent writes summaries; server validates token caps, child parity, and privacy before atomic commit.
- **8 Invariants + Crash Recovery:** `treemem check` and `treemem rebuild` treat the hierarchical tree as a rebuildable cache over an append-only daily ledger.

---

## J. Testing and Validation
- **378 pytest tests** documented in `README.md:475-488` covering unit behavior, concurrency locking, `SIGKILL`/mid-write crash simulation, security/privacy, and Hypothesis randomized operation sequences. *(Not re-run in this session per user instruction.)*

---

## K. Deployment and Production Readiness
- **Classification:** Functional Application / Developer Tool (pip/uvx installable CLI + MCP stdio server + local authenticated dashboard, CI via GitHub Actions).
- **Constraints:** Single-agent local daemon; not designed for distributed multi-user concurrent sync.

---

## L. Security, Scalability and Technical Debt
- **Security Controls:** Operator-only `TREEMEM_ALLOW_REVEAL=1`, dashboard token auth (`?t=<token>`, `0o600` `.dashboard_url`), Unicode NFC path validation, case-collision rejection, lexical leak scanning.
- **Limitations:** Lexical leak validator can be bypassed by careful paraphrasing; small vaults (<30 facts) favor flat dumps on total wire tokens; full 47-question 3-arm real-LLM large-vault run is still pending (`README.md:452`).

---

## M. Technical Interview Preparation
- **Key Questions:**
  1. Why does TreeMem lose on total wire tokens on an 8-fact vault despite an 82.45% payload reduction? *(Tool schema + system prompt ~1,100–1,862 tokens resent on every hop).*
  2. How do you guarantee crash safety without a relational DB? *(Append-only daily log + `.placements.jsonl` journal + atomic `.tmp`-and-rename + `treemem rebuild`).*
  3. How do you prevent an LLM from bypassing privacy controls? *(Server-side `TREEMEM_ALLOW_REVEAL=1` env gate; `reveal=true` from model is only a request).*
- **30s Pitch:** "TreeMem is an MCP hierarchical memory server for LLM agents stored as plain Markdown with an append-only ledger, 8 crash-recovery invariants, and a live Cytoscape X-Ray dashboard—cutting memory payload tokens by 82.45% on real-LLM benchmarks while enforcing operator-gated privacy."

---

## N. Missing Information Requiring Confirmation
- Whether TreeMem is used by external developers (stars/downloads) beyond local Antigravity/Claude Desktop integration.

---

## O. Role-Specific Relevance
| Role | Score (/10) | Reasoning |
|---|---|---|
| LLM/GenAI Engineer Intern | 9.5/10 | MCP server, context optimization, honest multi-turn vs flat benchmarking |
| Backend Engineer Intern | 9.0/10 | Atomic storage, 8 invariants, crash recovery, concurrency, SSE streaming |
| AI/ML Engineer Intern | 9.0/10 | Retrieval gating (BM25 + TF-IDF), rigorous ablation/eval harness |
| Software Engineer Intern | 9.0/10 | 378 tests, property-based testing, CLI + web dashboard |
| Forward Deployed Engineer Intern | 8.5/10 | Practical MCP integrations for Claude/Cursor/Antigravity |
| ML Engineer Intern | 7.5/10 | Retrieval/IR focus rather than model training |

---

## P. ATS Keyword Inventory
- **Strong Evidence:** Python, Model Context Protocol (MCP), FastAPI, SSE, BM25, TF-IDF, scikit-learn, tiktoken, Pytest, Hypothesis, Cytoscape.js, Atomic File I/O, Crash Recovery, Hierarchical Memory, GitHub Actions.
- **Supporting Evidence:** sentence-transformers, Groq, Obsidian-compatible Markdown.

---

## Q. Final Achievement Inventory
| Achievement | X | Y | Z | Evidence | Resume Ready? |
|---|---|---|---|---|---|
| Hierarchical MCP Memory | Cut memory payload tokens | -82.45% (n=12 real LLM), -99.36% (10k synth) | Parent-first tree descent + 12 MCP tools | `bench/results/`, `mcp_layer.py` | Yes |
| Guided Descent Gate | Reduced multi-hop overhead | -30.3% hops (3.83→2.67), -27.6% wire tokens | Hybrid TF-IDF/lexical stopping gate | `README.md:387-391` | Yes |
| Privacy & Leak Guard | Prevented private data leaks | 0 leaks vs 1 in flat dump | Inherited masking + operator `reveal` gate | `tree_manager.py`, `README.md:222` | Yes |
| Crash-Safe Storage | Enforced 8 structural invariants | 378 documented tests (incl. Hypothesis) | Atomic renames + append-only log + rebuild | `store.py`, `health.py` | Yes |
| X-Ray Dashboard | Enabled live recall observability | Real-time SSE graph + token meter | FastAPI + SSE + Cytoscape.js | `event_bus.py`, `README.md:156` | Yes |
