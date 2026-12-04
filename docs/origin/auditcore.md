# AuditCore origin notes

devgovern was extracted from AuditCore's repository-local development-governance
machinery. The original evidence lives in AuditCore specifications and ADRs;
those documents are not copied here because they contain project-specific
context. This page keeps the public, non-sensitive mapping needed to explain
why each rule exists.

<a id="spec-152"></a>
## spec 152 — contract convergence

Multiple AI-tool entry files drifted apart. The lesson became R1: one resident
contract, generated tool entry points, and drift checked by a command.

<a id="spec-172"></a>
## spec 172 — unregistered write guard

Tests and automation could write outside registered boundaries and contaminate
real project data. The lesson became R6: writable locations are registered and
new unregistered writes are ratcheted down.

<a id="spec-173"></a>
## spec 173 — redline gate and signal routing

Important red-line tests could be missed when gates were organised by speed,
and failures could remain buried in logs. The lessons became R2 and R4.

<a id="spec-175"></a>
## spec 175 — governance integrity

Baselines could be silently weakened, temporary exceptions could become
permanent, and major decisions lacked reconstructable challenge records. The
lessons became R5, R7 and R13.

<a id="spec-177"></a>
## spec 177 — logical domain map

A flat implementation directory grew faster than its architecture. The lesson
became R8: domain boundaries and dependency direction exist before code grows.

<a id="spec-178"></a>
## spec 178 — generic tool adoption

AuditCore replaced bespoke pieces with pinned generic tools where possible:
rulesync, gitleaks, jscpd, lychee, markdownlint and scc. The lessons feed R1,
R9 and R10.

<a id="spec-179"></a>
## spec 179 — health check

The checks themselves were not checked: missing heartbeats, stale branches,
ineffective drills and over-budget commands had no single review surface. The
lessons became R11 and parts of R7/R12.

<a id="spec-180"></a>
## spec 180 — legacy inventory

Temporary compatibility and inventory items needed explicit expiry or removal.
The lesson became R7.

<a id="spec-189"></a>
## spec 189 — backlog ledger

Deferred work was scattered across specs, issues and conversation context. The
lesson became R15: one ledger, visible ageing, and explicit keep/drop decisions.

<a id="spec-190"></a>
## spec 190 — merge queue adoption

Local branch pushes and merge-queue verification were separated so developers
do not pay the full validation cost on every push while final merged content is
still fully verified. The lesson informs R3 and R12.

<a id="adr-211"></a>
## ADR-211 — engineering gates separate from product gates

A technical green pipeline is not the same thing as business or engagement
completion. The lesson informs R2's separation of gate importance from speed.

<a id="adr-214"></a>
## ADR-214 — heavy acceptance only at checkpoints

Heavy acceptance embedded in everyday tasks made specifications impossible to
close. The lesson became R14.

<a id="adr-223"></a>
## ADR-223 — logical domain map and layering

AuditCore chose logical domains and dependency directions before physical
renaming. The lesson became R8.
