# Gadren requirements — CONSISTENCY-AXIS REVIEW

**Review object:** `dev-docs/REQUIREMENTS.md` at Gadren `b2251e746f5308682942769f44703f384c17ea7e`, consolidated draft dated 16 December 2026  
**Baseline:** `grip-pyrolyze-wz` `6963b110c83ef872be3d181e84e871294fa0d9e0`, Gadren blob `a7d1361f03b3708d42f55887bc49a1f34a641e80`, read with `git show HEAD:`  
**Date:** 16 December 2026  
**Axis:** Consistency with operator decisions, dependency contracts and proposed verification. Independent, adversarial, read-only. The other axis runs in parallel. Nothing here relies on it. Filed verbatim by the lane owner.

**Verdict: NO-GO** — one P2 blocks. I pre-commit to GO on a revision that resolves P2-1 as specified.

---

## 0. Evidence base

Start and end `git rev-parse` returned the identical tuple above. Read both workspaces’ instructions, the full `dev-docs/Requirements-ReviewBrief.md`, Gadren lines 1–153 and `git diff HEAD^ HEAD` for the draft. Checked the following via `git show` or `git grep`.

- `pyrolyze-gryth` `c6fa2957c6ab464f36d0ac605a5120d663ed2392`, `README.md` lines 3, 42–48, 73–80.
- `gyldan-shared` `ad2f2d053b7d7bb9fec9a36ec171c4e9205534fc`, `dev-docs/REQUIREMENTS.md` lines 210–214, 544–545, 642–647, 889–891, 1169–1172.
- `gyldan-shared-py` `971b47c022e56bbd8777a0de5674968f1858d2c0`, `src/gyldan_shared/core_provider.py` lines 426–428 and `native/core_provider.h` lines 1217–1230.

## Problem, requirement provenance, and scope

The operator wants one portable Task Manager with independent monitoring and historical inspection. The consolidation drops part of the portability requirement. Gryth already documents portable registration and host-managed docking. A local wording and verification correction suffices. Only Gadren requirements, review records and necessary GWZ-managed locks are authorised. All dependencies remain reference-only. No implementation prerequisite or architectural redesign emerged.

## 1. Findings

### [P2-1] Provider independence stops at the view

G2–G3, lines 17–23, and the check at line 126 omit the operator’s explicit requirement for provider-independent Gryth **plugins**. The previous G3 also kept toolkit APIs out of tool code. A plugin can supply a portable declarative view while branching on Qt and Tk for action dispatch or lifecycle handling. Both provider runs can pass, yet a third provider requires rewriting plugin logic. Gryth permits provider-specific registrations, so registration alone cannot enforce portability.

Require both Gadren plugins to keep their logic and views provider-independent. Amend the check to exercise the same plugins unchanged across two providers and inspect plugin actions and lifecycle code for toolkit dependencies. Closure requires that the branching example fail the revised criteria. This is a document omission, with no new architectural root.

## 2. Invariant analysis

G1 and G5 distinguish target qualification from achieved performance. The formula yields 1% for 10 ms CPU per second, correctly failing headless and passing combined. G4 and G6–G13 preserve process history, local storage, SSH/TAUT, mode ownership, key protection and explicit force confirmation. G7 respects one writer per unit. G14 correctly separates expiry from reclamation. SHR-72 retains committed journal history and the native closure path calls `handle().close()`.

## 3. Risks and next action

Physical capacity under pinned readers, remote cost attribution and platform benchmarks remain open. Correct P2-1 and return the revised tuple for focused review.
