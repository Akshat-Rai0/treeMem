---
type: project-documentation
project: TreeMem
document: low-level-design
status: ongoing
tags:
  - project
  - engineering
  - documentation
  - lld
  - architecture
last-reviewed: 2026-12-28
---

# TreeMem — Low-Level Design (LLD)

Companion doc: `treeMem - HLD.md`. This document specifies classes, functions, data structures, and algorithms inside `src/treemem/`. All paths verified against the repo.

## 1. Package layout

```
src/treemem/
├── cli.py               # CLI: init/check/rebuild/compress/serve
├── mcp_layer.py         # 12 MCP tool handlers (JSON-RPC stdio)
├── tree_manager.py      # ~1,615 LOC — core orchestration
├── store.py             # ~353 LOC — atomic md IO + locks
├── log_writer.py        # ~314 LOC — append-only ledger
├── index.py             # ~678 LOC — BM25 + TF-IDF + dense
├── health.py            # ~211 LOC — invariant checks
├── events.py            # ~111 LOC — pub/sub + .events jsonl
├── descent_gate.py      # ~371 LOC — stop/descend/fallback
├── tokenizer.py         # tiktoken cl100k_base + fallback
├── transclusion.py      # ![[node#ref]] embeds + backlinks
├── auto_compress.py     # ~284 LOC — Groq LLM compressor
├── embeddings.py        # ~336 LOC — pluggable providers
├── reveal_policy.py     # TREEMEM_ALLOW_REVEAL gate
└── dashboard/server.py  # ~353 LOC — FastAPI + SSE
```

## 2. Core data model

### `NodeData` (`store.py`)

```python
class NodeData:
    name: str
    summary: str = ""
    children: list[dict] = []        # [{"label": ..., "teaser": ...}]
    facts: list[dict] = []           # [{"fact": ..., "entry_id": ..., "volatile": bool}]
    aliases: list[str] = []
    dirty: bool = False
    updated: str | None = None       # ISO-8601
    tokens: int = 0
    sensitivity: str = "normal"      # "normal" | "private"
    children_cap: int = 12
```

Each node = one directory containing `summary.md` = YAML frontmatter (name, aliases, dirty, updated, tokens, sensitivity, children_cap) + free-text summary + `## Children` list + `## Facts` list.

### Vault file formats

- **Log line** (`log/YYYY-MM-DD.md`): `- <entry_id> | <time> | session=<s> | fact: <text> | hint: <path> | sens=<..> | supersedes=<id> | retracts=<id> | valid_from=<d> | valid_to=<d>`
- **Placement record** (`.placements.jsonl`): `{ts, entry_id, path, sensitivity, volatile, sha256}`
- **Event record** (`.events/YYYY-MM-DD.jsonl`): `{type, path, tokens, query_len, query_hash, ts}` — query text stored only as length + SHA-256 prefix (privacy).

## 3. Class design — the engine

### `TreeManager` (`tree_manager.py`) — the god object

Constructed once per process (`get_manager()` singleton in `mcp_layer.py`):

```python
class TreeManager:
    def __init__(self, root_dir: Path, embedding_provider=None):
        self.root_dir = Path(root_dir).resolve()
        self.store = Store(self.root_dir)
        self.log_writer = LogWriter(self.root_dir)
        self.event_bus = EventBus(self.root_dir)
        self.index = SearchIndex(embedding_provider, is_private_path_fn=self.is_private_path)
        self.health_checker = HealthChecker(self.store, self.log_writer)
        self.transclusion_mgr = TransclusionManager(self.store, is_private_fn=self.is_private)
        self.descent_gate = DescentGate()
        # init_tree() → rebuild_index() → transclusion rebuild
```

**Path validation functions** (module-level, pure):

```python
def validate_segment(segment: str) -> str:
    """1-100 chars, NFC, first char alnum, allowed [_-.+# + combining marks],
    no ../log/, no leading/trailing space, no '..' runs, no control chars."""

def norm_path(path: str) -> str:
    """Normalize vault-relative path: NFC, ≤8 depth, no traversal/absolute.
    Root is ''."""

def parent_path(path: str) -> str
def get_ancestor_paths(path: str) -> list[str]   # root-to-leaf order
```

**Public API** (each maps 1:1 to an MCP tool or CLI command):

```python
def remember(self, fact, hint="", sensitivity="normal",
             supersedes="", retracts="", valid_from="", valid_to="") -> dict
    # → {entry_id, candidates:[{path, score}]}

def place(self, entry_id, path, sensitivity="normal", volatile=False) -> dict
    # lock_paths(ancestors+[path]) → append fact to leaf ## Facts
    # → mark leaf+ancestors dirty (skip transclusion-embedding ancestors)
    # → append .placements.jsonl → emit 'write' event

def recall(self, path="/", query="", follow=False, max_depth=3,
           reveal=False, include_history=False, at="") -> dict
    # follow=True → _guided_recall() loop; else single-node read

def expand(self, path, reveal=False, include_history=False, at="") -> dict
def compress(self, path, reveal=False, include_history=False, at="") -> dict
    # returns {prompt, children_text, node} — agent-side LLM summarizes

def commit_summary(self, path, text, expected_updated=None, force=False) -> dict
    # lock → re-read → 409 if expected_updated mismatch
    # validate: ≤150 tokens, ## Children == disk subdirs, privacy teaser rules
    # → write_node_atomic → dirty=false → emit 'summary'

def search(self, query, limit=10, reveal=False, include_history=False, at="") -> dict
def split(self, path, groups: dict[str, list[str]]) -> dict
    # repartition over-cap node's children into new subtopic dirs
def retract(self, entry_id: str) -> dict       # tombstone; hidden unless include_history
def status(self) -> dict                      # nodes, facts, dirty count, violations, tokenizer
```

### `Store` (`store.py`) — filesystem safety layer

```python
class Store:
    def read_node(self, norm_path) -> NodeData | None
def write_node_atomic(self, norm_path, node) -> None
    # tmp file + os.replace; fsync; preserves file mode

@contextmanager
def lock_paths(self, paths: list[str], timeout=5.0)
    # acquires .locks/<sha1(path)> in strict root-to-leaf order → deadlock-free

def find_case_conflict(self, norm_path) -> tuple | None
    # macOS case-insensitive FS guard: 'Foo' vs 'foo'
def list_child_dirs(self, norm_path) -> list[str]
```

### `LogWriter` (`log_writer.py`) — ground truth

```python
class LogWriter:
    def append(self, fact, hint, sensitivity, supersedes, retracts,
               valid_from, valid_to, session) -> str
    # entry_id = f"{date}#{NNN}" where NNN = highest parsed seq + 1
    # stat-validated cache avoids re-parsing whole file per append
    # thread lock + fcntl for cross-process safety
```

### `SearchIndex` (`index.py`) — retrieval

```python
class SearchIndex:
    def __init__(self, embedding_provider=None, is_private_path_fn=None)
        # _entry_corpus: entry_id → tokens
        # _node_corpus:  path → tokens
        # _embedding_cache: LRU(maxsize=1000)

    def add_entry(self, entry_id, text, hint="")
    def refresh_node(self, path, text, aliases)
    def search(self, query, limit=10, reveal=False) -> list[dict]
        # BM25 base; if embeddings enabled → blend dense + TF-IDF + lexical
    def suggest_placement(self, query, limit=5) -> list[dict]
        # scores candidate nodes for `place` suggestions
    def rebuild_index(self)   # full rebuild from log + nodes on startup
```

### `DescentGate` (`descent_gate.py`) — the recall algorithm

```python
class DescentGate:
    def evaluate(self, query, parent_path, parent_summary,
                 children: list[dict], eager_descent=False) -> dict
    # returns {action, parent_sufficient, confidence, suggested_child,
    #          parent_score, child_score, parent_coverage}
    # action ∈ {"stop", "descend", "search_fallback"}
```

Scoring (per query):
1. Tokenize query + parent + each child teaser (lowercase, stopword drop, light stemming).
2. `lexical_score = (2·|content∩query| + 0.5·|expanded∩query|) / (2·|content|)`
3. `tfidf_cosine` if sklearn present.
4. `hybrid = 0.5·cosine + 0.5·lexical`.
5. `parent_coverage` = mean fraction of query content-words covered by parent.

Decision rules:
- **stop** if `parent_score ≥ 0.25` AND `parent_coverage ≥ 0.5` (parent already answers).
- **descend** if `child_score > parent_score + 0.15` OR child adds query terms parent lacks.
- **search_fallback** otherwise (confidence 0.40) → BM25.
- Private child → descent halted with `stopped_reason="private"`.

`_guided_recall` in TreeManager loops this up to `max_depth`, emitting a `recall` event per step (powers dashboard node highlighting).

### Supporting classes (brief)

| Class | File | Key methods |
|---|---|---|
| `HealthChecker` | `health.py` | `check_all()` → 9 invariants; `os.scandir` walk (~5× faster than glob) |
| `TransclusionManager` | `transclusion.py` | resolve `![[path#ref]]` at read time; `MAX_EMBEDS_PER_SUMMARY=5`; backlink index; volatile facts embed without dirtying parents |
| `EventBus` | `events.py` | `emit(type, **kw)`, `subscribe(run_id)` async gen; writes `.events/*.jsonl` |
| `AutoCompressor` | `auto_compress.py` | daemon thread 30s interval; bottom-up dirty-node compression via Groq `qwen/qwen3.8-27b` (httpx, 4 retries, key rotation); never sends private content unless reveal gate open |
| `EmbeddingProvider` | `embeddings.py` | 3 impls: deterministic hash (128-dim, testing), OpenAI-compatible (httpx), sentence-transformers (`all-MiniLM-L6-v2`); off by default |
| `RevealPolicy` | `reveal_policy.py` | `resolve_reveal(requested) → (effective, denied)`; denial note instructs agent to ask user |
| `Tokenizer` | `tokenizer.py` | tiktoken `cl100k_base`; ~1.3× word-count fallback; `status()` reports active tokenizer |

## 4. MCP layer (`mcp_layer.py`)

```python
@mcp.tool()
def remember(fact: str, hint: str = "", sensitivity: str = "normal",
             supersedes: str = "", retracts: str = "",
             valid_from: str = "", valid_to: str = "") -> str: ...

@mcp.tool()
def recall(path: str = "/", query: str = "", follow: bool = False,
          max_depth: int = 3, reveal: bool = False,
          include_history: bool = False, at: str = "") -> str: ...
# ... 10 more: place, retract, expand, compress, commit_summary,
#             search, split, rebuild, status, auto_compress
```

Responsibilities: JSON-schema declaration per tool, parameter validation, calls `get_manager()` singleton, applies `resolve_reveal()` before returning private content, serializes results to JSON strings.

## 5. Dashboard (`dashboard/server.py`)

FastAPI app bound to `127.0.0.1:8765`, token auth via `.dashboard_url` file.

| Endpoint | Method | Purpose |
|---|---|---|
| `/api/tree` | GET | Whole tree skeleton for Cytoscape.js |
| `/api/node?path=` | GET | Single node detail |
| `/api/node` | PUT | Summary edit — returns **409** on `expected_updated` conflict |
| `/api/compress` | POST | Trigger compression prompt fetch |
| `/api/events` | GET | Recent events |
| `/api/stream` | GET (SSE) | Live event stream via `EventBus.subscribe` |
| `/` | GET | Served SPA (Cytoscape.js tree viz) |

Write endpoints re-validate through `TreeManager` — dashboard is not a backdoor around invariants. Private nodes masked server-side.

## 6. Concurrency & safety model

- **Single writer**: one process owns all mutations → no distributed locks needed.
- **Lock ordering**: `lock_paths` always acquires root→leaf; timeout 5s → `LockTimeout` surfaced as tool error.
- **Atomic writes**: tmp+rename means readers never see partial `summary.md`.
- **Optimistic concurrency**: `commit_summary(expected_updated=...)` → 409 forces agent to re-read and retry.
- **Case-collision**: `find_case_conflict` guards macOS/Windows case-insensitive filesystems.
- **Privacy layering**: (a) `is_private(path)` walks ancestors; (b) reveal gate env; (c) ancestor summaries/teasers can never contain private facts (invariant 7); (d) event log stores query hash not text.

## 7. Algorithm notes

- **Placement suggestion**: `remember` → `index.suggest_placement(query=hint+fact)` scores nodes by BM25/dense similarity → top candidates returned to agent, which chooses final path in `place`.
- **Rebuild**: `rebuild` replays `log/*.md` + `.placements.jsonl` to reconstruct every node — the proof that summaries are derived data.
- **Auto-compress**: scans for `dirty=true` nodes bottom-up (children before parents), sends child text to Groq, calls `commit_summary` internally. Respects privacy and token caps.
- **Temporal model**: facts carry `valid_from/valid_to`; `supersedes`/`retracts` link entries; temporal index built in single pass for hidden-ID/retractor lookups.

## 8. Testing surface

446 tests in `tests/` covering: path validation edge cases, lock ordering, atomic write integrity, descent-gate decisions (A/B via `bench/gate_offline_eval.py`), invariant checker, transclusion, privacy masking, rebuild round-trip.
