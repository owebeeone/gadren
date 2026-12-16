# Gadren requirements — SAFETY-AXIS REVIEW · Round 1

**Review object:** `dev-docs/REQUIREMENTS.md`, revised draft, Gadren `1bd12f753e369a88c661b91e78420fb53a9ef0cd`

**Baseline:** `grip-pyrolyze-wz` `7d7813ca034728470db6755bfd10eadf512c8cd6`, requirements blob `e2e8147112a02e124865118810d8fc70785c7ff5`

**Date:** 16 December 2026

**Axis:** Focused Safety re-review, including feasibility and adverse interleavings. Independent, peer-blind and read-only. Filed verbatim by the lane owner.

**Verdict: GO** — Both prior findings closed. No new findings or architectural roots.

## Prior-finding closure table

| ID | Disposition claimed | Verified on corrected tree | Status |
| --- | --- | --- | --- |
| P3-1 | Exercise PID reuse during confirmation | Line 134 replaces the verified target while confirmation is pending. Confirmation must fail against the stale identity and leave the replacement alive. | Closed |
| P3-2 | Exercise a fresh query from the existing viewer | Line 135 requires safe snapshot completion and separate exclusion of expired data from a fresh query outside that snapshot by the same viewer. | Closed |

## Changed-range analysis

G2 now covers actions and lifecycle handling. Lines 128–129 reject provider-specific plugin branches even when both providers run successfully and preserve multi-instance checks. G13 and G14 changes refine proposed checks. No product changes outside the plan. Diff statistics show only requirements and review records in Gadren, plus the workspace lock and integrity marker.

## 0. Evidence base

Start and end `git rev-parse` checks matched the tuple above. Read `dev-docs/Requirements-RemPlan.md`, the original Safety report, the requirements diff from `b2251e746f5308682942769f44703f384c17ea7e`, both repository diff statistics and revised lines 17–26, 93–107 and 128–135 via `git show HEAD:`. No runtime tests or mutations.

## Problem, requirement provenance, and scope

Provider independence, verified process identity and safe concurrent expiry follow from the operator brief. Gadren owns the plugin and action checks. The viewer must exclude expired records from fresh queries. Both original gaps admit local document corrections without new dependency guarantees. Dependencies remain reference-only.

## 2. Invariant analysis

An action targeting a replacement PID now explicitly fails the scenario. A viewer caching expired buckets across queries also fails, even when newly attached readers behave correctly. Neither correction prescribes a platform mechanism or assumes physical reclamation.

## 3. Risks and next action

Platform identity binding and storage reclamation still require implementation evidence. Merge this verdict for draft acceptance only.
