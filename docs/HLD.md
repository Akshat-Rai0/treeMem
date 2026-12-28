---
type: project-documentation
project: TreeMem
document: high-level-design
status: ongoing
tags:
  - project
  - engineering
  - documentation
  - hld
  - architecture
last-reviewed: 2026-12-28
---

# TreeMem — High-Level Design (HLD)

Companion doc: `treeMem - LLD.md` (module/class-level detail). This document describes *what* the system is, *which* major components exist, and *how* they connect — before drilling into implementation.

## 1. What it is

TreeMem is a **hierarchical, agent-writable memory system for LLM agents**. It exposes memory as a tree of Markdown files (`summary.md` per node) with an append-only log as ground truth, and gives agents 12 MCP tools plus a local web dashboard to read, write, compress, and search that memory.

The core design bet: **agents remember facts verbatim in an append-only log, then progressively compress them into summaries organized as a tree** — so recall is cheap (read a summary, stop early) while ground truth is never lost.

## 2. Design goals & constraints

| Goal | How the design delivers it |
|---|---|
| Human-readable, portable memory | Plain Markdown + YAML frontmatter; no database |
| Cheap recall for agents | Parent-stop guided descent + ≤150-token summaries |
| Never lose information | Append-only `log/YYYY-MM-DD.md` is the ground truth; tree is rebuildable |
| Agent-safe writes | Path validation, branching caps, token caps, atomic writes, file locks |
| Privacy control | `sensitivity=private` nodes masked; reveal requires operator env gate |
| Single-process simplicity | One process hosts MCP server + HTTP dashboard + CLI |

## 3. System context

```mermaid
flowchart LR
    subgraph External["External world"]
        Harness["Agent Harness<br/>(Claude Desktop, Cursor, Devin, Antigravity)"]
        Browser["Browser<br/>(dashboard user)"]
        Groq["Groq API<br/>(optional LLM compressor)"]
        Embed["Embedding provider<br/>(optional: OpenAI-compat / sentence-transformers)"]
    end

    subgraph TreeMem["TreeMem — single local process"]
        MCP["MCP stdio server<br/>12 JSON-RPC tools"]
        HTTP["FastAPI dashboard<br/>127.0.0.1:8765 + SSE"]
        Core["Core engine<br/>TreeManager + Store + LogWriter + Index"]
    end

    subgraph Disk["Vault directory (the only persistent state)"]
        Summaries["summary.md per node"]
        Logs["log/YYYY-MM-DD.md"]
        Meta[".placements.jsonl · .locks/ · .events/"]
    end

    Harness -->|stdio JSON-RPC| MCP
    Browser -->|HTTP + SSE| HTTP
    MCP --> Core
    HTTP --> Core
    Core -->|optional| Groq
    Core -->|optional| Embed
    Core --> Disk
```

## 4. Major components (HLD view)

| Layer | Component | Responsibility |
|---|---|---|
| **Interfaces** | `mcp_layer.py` | 12 tool schemas, param validation, JSON replies, reveal-policy enforcement |
| | `cli.py` | `init / check / rebuild / compress / serve` operator commands |
| | `dashboard/server.py` | FastAPI REST + SSE on loopback, token auth, read-mostly with 2 guarded writes |
| **Core engine** | `tree_manager.py` (~1.6k LOC) | Path normalization/validation, node CRUD, dirty propagation, branching caps, privacy, guided descent, commit validation |
| | `store.py` | Atomic `summary.md` read/write (tmp+rename), root-to-leaf file locks, case-collision detection |
| | `log_writer.py` | Append-only daily ledger with `date#NNN` entry IDs |
| | `descent_gate.py` | Per-query decision: `stop` / `descend` / `search_fallback` (hybrid lexical + TF-IDF) |
| | `index.py` | BM25 over log+nodes, candidate-node scoring for placement, optional dense vectors |
| | `health.py` | 8 core + 1 temporal invariant checks |
| | `transclusion.py` | `![[node#ref]]` embeds resolved at read time, backlink index |
| | `auto_compress.py` | Optional bottom-up dirty-node compression via external LLM |
| | `events.py` | In-process pub/sub + `.events/*.jsonl` replay log feeding SSE |
| | `reveal_policy.py` | `TREEMEM_ALLOW_REVEAL=1` operator gate for private content |

## 5. The two flows that define the architecture

### Write flow — remember → place → compress → commit

```mermaid
sequenceDiagram
    participant A as Agent (MCP)
    participant M as TreeManager
    participant L as LogWriter
    participant S as Store
    participant D as DescentGate/Index

    A->>M: remember(fact, hint, sensitivity)
    M->>L: append to log/YYYY-MM-DD.md
    L-->>M: entry_id (date#NNN)
    M->>D: suggest_placement candidates
    M-->>A: {entry_id, candidates}

    A->>M: place(entry_id, path)
    M->>S: lock_paths(root→leaf), append fact to leaf, mark ancestors dirty
    M->>M: append .placements.jsonl, emit 'write' event

    A->>M: compress(path) → gets prompt + child text
    A->>A: LLM generates summary text
    A->>M: commit_summary(path, text, expected_updated)
    M->>S: re-read in lock → 409 on conflict → validate caps → atomic write, dirty=false
```

### Read flow — recall with guided descent

```mermaid
flowchart TD
    Q["recall(path, query, follow=true)"] --> Loop{"depth < max_depth?"}
    Loop -->|yes| Read["read node summary + child teasers<br/>(privacy-masked unless reveal)"]
    Read --> Gate["DescentGate.evaluate(query, parent, children)"]
    Gate -->|"parent sufficient (stop)"| Done["return summary — cheap exit"]
    Gate -->|"descend to child"| Loop
    Gate -->|"search_fallback"| BM25["BM25 search over log+nodes (≤400 tokens)"]
    Gate -->|"private node"| Halt["halt — never enters private subtree"]
    BM25 --> Out["return results"]
    Done --> Out
```

The descent gate is the signature algorithm: it scores the parent summary against the query and each child's teaser, and only descends when a child is *sufficiently* better — otherwise it stops at the parent (cheap) or falls back to BM25.

## 6. Storage architecture — the vault

There is **no database**. The vault directory is the entire persistent state:

```
memory/
├── summary.md              # root catalog (frontmatter + ## Children + ## Facts)
├── log/YYYY-MM-DD.md       # append-only ground truth, entry IDs date#NNN
├── .placements.jsonl       # WAL of every placement decision
├── .locks/                 # per-path lock files (root-to-leaf ordering prevents deadlock)
├── .events/YYYY-MM-DD.jsonl# event replay log (SSE feed; query text hashed, not stored)
└── <topic>/<subtopic>/summary.md   # one file per tree node
```

**Key invariant set** (verified by `health.py`, 9 checks): every directory has a valid `summary.md`; every fact references a real log entry; `## Children` matches disk subdirs; wiping the tree + `rebuild` reconstructs everything from logs; dirty flag consistency; append-only log integrity; no private leakage into ancestor summaries; branching cap compliance; temporal consistency of supersede/retract.

## 7. Interfaces & deployment

- **MCP stdio** — primary interface for agents; 12 tools (`remember, place, retract, recall, expand, compress, commit_summary, search, split, rebuild, status, auto_compress`).
- **HTTP dashboard** — FastAPI on `127.0.0.1:8765`, token in `.dashboard_url` (mode 0600); REST (`/api/tree`, `/api/node`, `/api/events`) + SSE (`/api/stream`) + two guarded write endpoints (summary edit with 409, compress).
- **CLI** — `treemem init|check|rebuild|compress|serve`.
- **Deployment** — local single process; no Docker; `treemem serve <vault> --mcp` registers with agent harnesses via stdio config.

## 8. Cross-cutting design decisions

- **One writer, many readers**: the server process owns all writes; readers take no locks → no distributed coordination.
- **Append-only log = source of truth**: summaries are derived, compressible, and rebuildable; the log is never edited.
- **Privacy by masking, not access control**: private nodes exist in the tree but content is masked unless `reveal` + operator env gate; ancestors can never leak private facts (invariant 7).
- **Everything optional-but-pluggable**: embeddings (3 providers), auto-compress LLM (Groq), TF-IDF (sklearn) all degrade gracefully — BM25 + lexical always works.
- **Token-budgeted context**: `tiktoken` cl100k_base counts tokens everywhere caps matter (150-token summaries, 400-token search results).

## 9. What connects to what (quick map)

| If you want to change… | Touch |
|---|---|
| How agents call memory | `mcp_layer.py` tool schemas |
| Tree rules (depth, caps, dirty propagation) | `tree_manager.py` |
| File safety (atomicity, locks) | `store.py` |
| Ground truth format | `log_writer.py` + `rebuild` |
| Recall cost/quality | `descent_gate.py` + `index.py` |
| Dashboard visuals | `dashboard/server.py` + Cytoscape.js frontend |
| Compression intelligence | `auto_compress.py` (LLM) or agent-side `compress`/`commit_summary` |
