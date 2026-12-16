# Gadren Design — CONSISTENCY-AXIS REVIEW

**Review object:** `dev-docs/GadrenDesign.md`, draft at `3543cbaaf10ca73e794c7b1955295abf7cfc69d9`, blob `bbd93ee442b16294a5431c7f703c5ef7d07559a4`.
**Baseline:** `grip-pyrolyze-wz` `780b11640fc6a9027ad649ec783960ca2df9d296`. Reference revisions as listed in `dev-docs/GadrenDesign-ReviewBrief.md` lines 48–55.
**Date:** 16 December 2026
**Axis:** Consistency, interface shape and feasibility. Independent, adversarial, read-only. The other axis runs in parallel. Nothing here relies on it. Filed verbatim by the lane owner.

**Verdict: NO-GO** — one P2 blocks. Two P3 findings are nonblocking. I pre-commit to GO on a revision resolving P2-1 as specified.

---

## 0. Evidence base

`git rev-parse` matched the entire assigned tuple before and after inspection. Used `git show` for design 1–363, requirements 1–156 and brief 1–55. Both `git diff --stat HEAD^ HEAD` checks showed only design, brief and GWZ lock/integrity records.

Checked pinned sources with `git show` and `git grep`. Gadren `protocol.py` 26–60 and `feed.py` 44–61 confirm framing and replacement of pending snapshots. TAUT codec 1–17, Shape framing 1–21, stream wire 16–41 and snapshot_delta 18–64 substantiate the proposed starting point. Shared Python `tests/test_changes.py` 166–223 demonstrates named-root selection and resume. Gryth README 44–62 confirms portable registration, docking and guarded delivery. No builds or tests.

### Interface

Combined owns its monitors by default. Monitor-only survives viewer shutdown. View-only starts no collector. Startup settings precede Hello, Full and sequential Delta. Reconnection supplies a new baseline. Temporary identities lack a corresponding retirement transition.

## Problem, requirement provenance, and scope

The brief requires incremental capture without losing live accuracy or conflating process lifetimes. Replacing pending samples in the prototype cannot preserve that ordering. The proposed recorder addresses this locally. Only Gadren design, review evidence and necessary GWZ records are authorised. No dependency changes or additional prerequisite are justified. P2-1 needs a local reducer rule.

## 1. Findings

### [P2-1] Temporary observations cannot leave the live set safely

Lines 86–90, 121–133, 147–153, 347. G4 and the brief require accurate inventory without inferring exits. Two complete enumerations see PID 42 with inaccessible birth token. The collector assigns temporary A then B. Changing A joins by PID, exiting A falsely confirms death, adding B alone leaves duplicate live rows. This also occurs when identity becomes readable. Define temporary rows as sample-scoped, for example replacing their entire subset atomically each tick without exit evidence. Test denied → denied → identified status, including possible PID reuse. Expect one current row, preserved uncertain history, no invented exit or CPU continuity. This is a bounded lifecycle omission within the existing batch design, not an architectural root.

### [P3-1] Platform implementation is missing from the sequence

Lines 348–354. Phase 2 builds one adapter. Phase 8 assumes every G1 target can run. Assign remaining platform implementations or verified shared-adapter coverage before qualification. Check every target has a working bundled collector before budget testing.

### [P3-2] Dedicated environment ownership ends at installation

Lines 288–295, 352. A failed opt-in installation can leave a partial environment with unspecified reuse or cleanup. Document ownership, safe retry and removal guidance. Test interruption and cleanup while preserving preinstalled environments.

## 2. Invariant analysis

Sections 1–5 and phases 1–8 otherwise trace G1–G14. Shared SHR-20–21, 50–52, 62 and 72 support writer limits, fixed reads and the reclamation caveat. CPU thresholds remain strict. Encryption precedes persistence. Remote control remains conditional.

## 3. Risks and next action

Physical reclamation and performance remain unverified. Correct the temporary-row lifecycle and replay P2-1 against the revised text.
