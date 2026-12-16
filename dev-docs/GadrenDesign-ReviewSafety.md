# Gadren Design — SAFETY-AXIS REVIEW

**Review object:** `dev-docs/GadrenDesign.md`, draft including plan, 16 December 2026, blob `bbd93ee442b16294a5431c7f703c5ef7d07559a4`.
**Baseline:** Gadren `3543cbaaf10ca73e794c7b1955295abf7cfc69d9` in grip-pyrolyze-wz `780b11640fc6a9027ad649ec783960ca2df9d296`.
**Date:** 16 December 2026.
**Axis:** Safety, including recovery, privacy, destructive actions and interface feasibility. Independent, adversarial, read-only. The other axis runs in parallel. Filed verbatim by the lane owner.

**Verdict: NO-GO** — two P2 findings block. I pre-commit to GO on a revision resolving P2-1 and P2-2 as specified.

---

## 0. Evidence base

Start and end `git rev-parse` matched both commits and all three assigned blobs. Read `git show` of design lines 1–363, requirements 1–156 and review brief 1–55. Parent diffs contained only design, brief and GWZ lock/integrity records. Checked brief-pinned Gadren `c685daa` protocol and feed, TAUT `fcfbe0c` code generation, Shape `f86f0e9` framing, stream and snapshot refresh, Gryth `c6fa295` guarded delivery, Shared `ad2f2d0` SHR-20–21, 50–55, 62 and 72, and Shared Python `971b47c` packaging, close and `tests/test_changes.py` 166–221. No execution tests.

## Problem, requirement provenance, and scope

The operator needs continuous, protected history independent of views. The prototype overwrites pending snapshots, which would break incremental recording. The proposed committed reducer and independent readers address that problem through existing interfaces. Only the design, brief, review evidence and necessary lock records are authorised. Dependencies remain reference-only. Both findings require local contract clarification within the proposed architecture. Neither requires infrastructure changes. No architectural roots identified.

## 1. Findings

### [P2-1] A newly attached viewer lacks a freshness origin

Lines 41–42, 160–177, 270–283 and phase 5. G10 and G13 require stale data to remain distinguishable and ineligible for action. A monitor crashes after committing live status. Hours later a viewer receives that initial selection. Starting its silence deadline on delivery permits displaying the historical row as live until timeout. A newer query version alone also cannot prove sampling progress. Require the viewer to establish freshness from the last committed sample receipt or observed timely sampling progress before enabling live status. Treat unverifiable age conservatively. Test late attachment after a crash and unrelated commits without samples. Require immediate stale or unverified status and disabled actions until fresh evidence arrives.

### [P2-2] Age expiry lacks a trigger without a writer

Lines 249–256, 270–277 and phase 4. G14 requires fresh queries to exclude expired buckets. Stop the monitor while a completed bucket remains visible. Wait beyond its maximum age. A view-only reader resolving the last published generation still finds it visible. Shared SHR-51–52 provides published states, with no automatic application-level expiry. Require Gadren’s fresh-query visibility calculation to apply the effective age cutoff even without new commits. Leave partial-bucket policy open. Test an existing and newly opened viewer after expiry with the writer stopped. A previously pinned snapshot must still finish.

## 2. Invariant analysis

Wrong bases, partial inventories and retired callbacks cannot establish continuity. Protected fields are sealed before output, missing keys fail closed and key recovery refreshes details. Target rebinding, automatic force escalation and destructive retries are refused. The plan distinguishes pinned readers from actual journal reclamation.

## 3. Risks and next action

Headless key provisioning, safe OS identity binding, physical reclamation and workload qualification remain explicit validation risks. Amend the two reader contracts and their phase checks together, then replay both counterexamples.
