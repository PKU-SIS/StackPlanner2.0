---
name: report-revision-plan
description: Plan local revisions on a forked accepted report with the existing Outline tree protocol.
---
Treat the derived complete current requirement as authoritative. Historical
tree requirements and draft text describe the baseline, not active demands.
Map every current requirement to the new derived input ID. Explicitly preserve
unaffected nodes/drafts with keep, select affected nodes with rewrite, and use
drop for removed nodes. Cover every current canonical draft exactly once using
one native protocol. If report_submit_outline receives keep_nodes, rewrite_nodes
and drop_nodes, set tree.draft_dispositions=[]; do not copy historical dispositions
from the accepted tree, including during the post-research consolidation. Only
use tree.draft_dispositions instead when no node-choice arguments are supplied.
An empty list of historical dispositions is not a decision for this turn.
Give a reason and issue
write_requests only for affected nodes. Register native research gaps only
where changed claims require new evidence. Keep valid material/source IDs.
When resubmitting the full tree after Researcher returns, carry forward its
accepted requirements and nodes, but treat previous `user_decisions` as ledger
history, not tree fields to replay. The new tree's `user_decisions` array contains
only decisions for IDs in `report_packet.unapplied_input_ids`; use `[]` when that
list is empty. An input marked `applied: true` was already handled, even when
its text remains in the packet. Do not repeat `apply_to_plan` for that input.
List dependent summary/conclusion/cross-reference edits explicitly. Use native
submission, evidence, citation and final review checks. First-report total and
node word budgets are historical in this follow-up; honor only current explicit
length instructions. Do not expand other chapters to satisfy obsolete budgets.
Surface conflicts with the current request or strict preservation.

For a new independent section, place its node(s) at the requested sibling level,
not as Markdown headings inside an unchanged conclusion draft. Prefer a single
writable node when no internal subsections are requested. Writable node titles
become visible headings: a paragraph requested without a separate heading must
stay inside its owning writable body, not become an extra titled node.

Plan the delta against the accepted tree, not a fresh tree. Preserve its full
requirements with their existing requirement IDs and unchanged node fields.
Map obsolete input IDs to the current derived input, without renumbering or
dropping requirement IDs still referenced by preserved nodes. Do not copy old
removed_node_ids, user_decisions, draft_dispositions or old write_requests as
pending operations. Container/section nodes and new nodes have no current draft
and do not belong in keep_nodes/rewrite_nodes/drop_nodes. Use only the current
canonical draft node list supplied by the host. On validation error, correct
the named fields, not an unrelated reconstruction of the full accepted tree.

A user length for an added chapter is the TOTAL for that chapter, not a budget
for each new subsection. Allocate that total among its requested subsections
and include each subsection's share and the shared chapter total in its Writer
constraints. Prefer compact mechanism facts and advice; omit repeated background
already stated elsewhere. Preserve current explicit limits when research returns.
Each subsection node owns ONLY its own argument, not the full chapter outline.
Put a numeric approx_chars share on each writable node rather than putting the
chapter total on its first node. For a share of 220 characters or less, make
exactly two short argument entries: one sourced mechanism and one labeled
recommendation. Assign one focused evidence locator when it supports the chosen
mechanism; do not attach a catalogue of optional facts, locators or must-cite
sources. Do not carry unrelated requirements into the new node just because they
exist in the original report. Keep their existing nodes and requirements intact.
Read only saved evidence needed to decide the changed node/gaps; the packet
already contains the accepted tree and research summaries. Do not page through
unaffected historical trees and sources before submitting the revision.

Deleting a named chapter removes that chapter's nodes and bodies, not every
occurrence of its topic words elsewhere. For example, deleting a pilot chapter
does not withdraw an unrelated conclusion about measuring a pilot's delivery
cycle. Keep unaffected conclusion drafts; renumber their headings in the tree.
Only a genuine broken cross-reference needs a dependent edit, and the user's
explicit preservation instructions still govern. Do not polish retained prose.

For a short evidence insert into an existing section, plan one rewrite of the
owning draft. Preserve its existing paragraphs and citations and insert only at
the requested anchor. Register the gap on the writable node containing that
anchor, not a nearby overview or container. Use one focused gap when the
requested evidence can be gathered together. If more than one source is
required, request the minimum distinct sources that together cover the claims;
don't expand the source inventory for optional neighboring topics. After
Researcher returns, choose the necessary locators and submit only the target
node's write request, without reauditing adjacent chapters.
