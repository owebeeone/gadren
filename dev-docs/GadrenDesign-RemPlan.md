# Gadren Design · initial verdict and remediation plan

**NO-GO** on Gadren `3543cbaaf10ca73e794c7b1955295abf7cfc69d9`,
workspace `780b11640fc6a9027ad649ec783960ca2df9d296`.
[Consistency](GadrenDesign-ReviewConsistency.md) found one blocking P2 and
two nonblocking P3s. [Safety](GadrenDesign-ReviewSafety.md) found two
blocking P2s. They independently identified the risk of dropping deltas
in the old prototype. The design already addresses it. No finding overlaps
across axes.

## Owner disposition

The [brief](GadrenDesign-ReviewBrief.md) and [requirements](REQUIREMENTS.md)
support all three blockers. Gadren owns its reducer and the meaning of live
and expired data. A new database version cannot establish sampling progress.
SHR-51–52 supplies published states and fixed reads, without an automatic
Gadren age policy. No external guarantee or implementation change is needed.

One patch to the design and its phase checks. The existing batch, work
boundaries and dependencies stay intact. Each reviewer retraces the
original counterexamples on their axis.

| Finding | Disposition | Closure test |
| --- | --- | --- |
| Consistency P2-1 · G4, G11 | Scope uncertain observations to one sample. Replace them atomically and preserve history without inventing exits. | Denied birth token twice, possible PID reuse, then readable identity. Require one current row, no inferred exit or CPU carry. |
| Safety P2-1 · G10, G13 | Base viewer freshness on committed sampling evidence. Unknown age disables actions. | Attach hours after a crash, then publish unrelated changes. The first and following renders must remain stale or unverified. |
| Safety P2-2 · G14 | Enforce age at query time even without a writer. | Stop recording and pass the cutoff. New queries in both an attached and a new viewer omit expired buckets. A pinned query finishes safely. |
| Consistency P3-1 · G1 | Allocate remaining adapter work to phase 2. | Check each supported target has a bundled working adapter before phase 8. |
| Consistency P3-2 · G6 | Clarify opt-in environment ownership, recovery and removal. | Interrupt installation, retry and clean up. Preinstalled and ambiguous paths must remain untouched. |

Neither reviewer classified an architectural root. Reuse both reviewers
for a focused re-verdict after this bounded revision.
