# mempalace local patches (overlaid in the Docker image)

These files overlay the pip-installed `mempalace` package (pinned in
`requirements.txt`) at image-build time, via a `COPY` step in the Dockerfile
*after* `pip install`. They are LOCAL PATCHES carrying clearly-marked
`LIVING-MEMORY` blocks, kept here until upstreamed into mempalace proper.

## knowledge_graph.py — restated-fact date deliberator (2026-06-27)
Adds `single_valued` predicate handling + a `SINGLE_VALUED_PREDICATES`
registry (named_self, prefers_name, current_name, goes_by, current_model,
runs_on_model, current_provider). Restating a single-valued fact auto-closes
the prior open object; the DATE DELIBERATOR settles which value is current
(latest valid_from wins, out-of-order safe), history preserved. Fixes the
Jaina->Ellie->Jaina contradiction-pile bug where a web mind that renamed its
self multiple times left several `mind named_self X` triples open at once and
a new device fell back to the oldest name.

## miner.py + searcher.py — Living Memory lifecycle (ported from the private
harness, 2026-08-26, re-cut for mempalace 3.8.0)
`miner.py`: `_build_drawer_metadata`/`add_drawer` gain `lifecycle_status`
(default `active`), `confidence`, `origin`, `session_id`, `superseded_by`;
a front-matter directive parser (`- origin:`, `- confidence:`, `- session:`)
feeds them from any drawer's header. `searcher.py`: `search_memories(...)`
regains `include_stale: bool = False` — 3.8.0's rewritten hybrid-rerank
scoring loop had DROPPED this kwarg entirely, which is a hard break (harness
code calls it) not a soft one. Root cause + full upgrade procedure: palace
drawer `mempalace-version-drift-root-cause-2026-08-26` (galadriel wing).

## convo_miner.py — speaker-aware boundary chunking (2026-12-04)
Stock 3.8.0 `_emit_bounded` split a turn with a hard guillotine
(`content[i : i + chunk_size]`), so a word or contraction straddling the cut was
sliced in half (`... I'm` -> `'m thinking ...`) and every continuation drawer
lost the speaker prefix it continued — multi-speaker transcripts filed
unattributed drawers that read as someone else's speech. The overlay splits on
the widest natural boundary that fits (paragraph break -> line break -> sentence
end -> whitespace -> hard cut, which only a whitespace-free blob such as a hash
or base64 blob reaches), tracks the active speaker across lines (`Alice: `,
`[date] Bob: `) and re-prepends that label to continuation chunks when it is no
wider than a quarter of `chunk_size`. Invariants kept: `1 <= len(content) <=
chunk_size`, sequential `chunk_index`, zero dropped tokens, the
`min_chunk_size` floor still gates the whole call, and the cursor always
advances so pathological input terminates.

Base version patched: mempalace 3.8.0 (previously 3.3.2). If the requirements
pin changes, re-cut all four patches against the new base before bumping —
diff the new file layout against the anchor points first; 3.8.0 roughly
doubled/tripled both files' size (logstream, RFC 002/003 adapters, a backend
abstraction layer).
