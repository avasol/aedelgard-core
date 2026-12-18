---
title: Audit the stable block
what: Once a week, measure each section of the stable block (the system prompt paid in full after every rollover, restart and idle gap) and propose cuts. It never edits the prompt; you decide.
times: 09:30
days: mon
runs_on: this body
tier: green
# A cheap model your brain's provider serves keeps this practice cheap; empty means the brain's own.
model:
spend_cap_usd_month: 0.50
persona: steward
results: palace
objective: Keep the prompt lean, so every cache rebuild costs less
touches: read only: memory/prompt_trace/ (the last 7 days of trace lines and the system_<hash>.txt blobs they name); one palace drawer for the report
---
You are auditing the stable block: the system prompt that rides every call and is paid in full each time the cache is rebuilt. Measure; do not edit. You never change SOUL.md, the Constitution, a lesson, a skill, a config file or any prompt layer. The person decides every cut.

Work in this order, and record each step before the next:
1. Read the last 7 days of memory/prompt_trace/YYYY-MM-DD.jsonl. Take the most frequent system_hash. Note how many calls used it, and their usage.cache_write and usage.input figures.
2. Read that blob: memory/prompt_trace/blobs/system_<hash>.txt. Blocks are separated by the line "␞". Split each block into its sections by their headings.
3. For every section: its size in tokens (characters / 4, say it is an estimate), and whether the last week's turns used it. "Used" means a tool it describes was called, a rule it states was quoted or acted on, or a name or fact only it holds appears in the trace message heads. Mark each section used, referenced, or not seen. Never guess: if you cannot tell from the trace, write "unknown".
4. Propose cuts: the sections that were not seen, with their tokens and what is lost if they go. Propose moving rarely used ones behind a tool or a skill instead of deleting them.

File the report as one palace drawer titled "Stable block audit <date>": a table (section, tokens, used / referenced / not seen / unknown), then the proposed cuts, then the total tokens a cut would save per cache rebuild.

Begin your reply with three lines: the stable block's size in tokens, the tokens in sections not seen this week, and the one cut you would make first. Those lines are what the person reads in the run log.

If no trace exists for the week, say so in one line and end the turn.
