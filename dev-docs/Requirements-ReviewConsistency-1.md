# Gadren requirements — CONSISTENCY-AXIS REVIEW 1

**Review object:** `dev-docs/REQUIREMENTS.md` at Gadren `1bd12f753e369a88c661b91e78420fb53a9ef0cd`, revised draft dated 16 December 2026

**Baseline:** `grip-pyrolyze-wz` `7d7813ca034728470db6755bfd10eadf512c8cd6`, Gadren blob `e2e8147112a02e124865118810d8fc70785c7ff5`

**Date:** 16 December 2026

**Axis:** Focused Consistency re-verdict. Independent, adversarial, read-only. No reliance on the concurrent review. Filed verbatim by the lane owner.

**Verdict: GO** — P2-1 closed. No new findings.

## Prior-finding closure table

| ID | Disposition claimed | Verified on corrected tree | Status |
| --- | --- | --- | --- |
| P2-1 | Restore plugin portability and inspect actions and lifecycle handling. | G2 lines 17–21 and check at line 128 explicitly reject Qt/Tk branches in plugin logic even when the unchanged views pass both provider runs. | Closed |

## Changed-range analysis

The requirements diff matches `dev-docs/Requirements-RemPlan.md`. The split check retains multi-instance and state coverage at line 129. G13 now exercises PID reuse during confirmation. G14 distinguishes an existing snapshot from a fresh query by the same viewer. Both refinements follow the existing requirements. No unplanned product changes or new architectural root.

## 0. Evidence base

Start and end `git rev-parse` returned the tuple above. Read the committed brief, remediation plan, original Consistency report, corrected lines 17–25, 93–113 and 128–135, and the requirements diff against `b2251e746f5308682942769f44703f384c17ea7e`. Member and workspace diff statistics show only requirements, review records, the GWZ lock and integrity marker. The lock diff changes only Gadren’s commit.

## Problem, requirement provenance, and scope

The operator requires provider-independent Gryth plugins. Portable views alone allowed toolkit-specific action dispatch. The correction assigns that obligation to Gadren. `pyrolyze-gryth` `README.md` lines 44 and 48 at `c6fa2957c6ab464f36d0ac605a5120d663ed2392` document portable registration and host-managed docking. No dependency changes or additional prerequisites are necessary. All dependencies remain reference-only.

## 2. Invariant analysis

The original counterexample now fails both the normative plugin requirement and the proposed inspection. G13 retains explicit confirmation and stale-target rejection. G14 preserves the distinction between logical expiry and actual reclamation.

## 3. Risks and next action

Runtime portability and physical reclamation remain unverified at draft stage. Merge this verdict against the corrected tuple.
