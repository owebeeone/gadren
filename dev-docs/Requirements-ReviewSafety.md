# Gadren requirements — SAFETY-AXIS REVIEW

**Review object:** `dev-docs/REQUIREMENTS.md`, consolidated draft dated 16 December 2026, Gadren `b2251e746f5308682942769f44703f384c17ea7e`  
**Baseline:** `grip-pyrolyze-wz` `6963b110c83ef872be3d181e84e871294fa0d9e0`, requirements blob `a7d1361f03b3708d42f55887bc49a1f34a641e80`, read via `git show HEAD:`  
**Date:** 16 December 2026  
**Axis:** Safety, including technical feasibility and adverse interleavings. Independent, adversarial, read-only. The other axis runs in parallel. Nothing here relies on it. Filed verbatim by the lane owner.

**Verdict: GO** — Two nonblocking P3 acceptance coverage findings. No architectural root identified.

---

## 0. Evidence base

Start and end `git rev-parse` checks matched the tuple above. Read both workspaces’ `AGENTS_GWZ.md` and `AGENTS.md`, the Safety prompt, complete `Requirements-ReviewBrief.md`, draft lines 1–153 and its `HEAD^` diff. Inspected G14 references via `git show` at the revisions below. No builds, installations or mutations.

## Problem, requirement provenance, and scope

The operator requires historical inspection of sensitive process details alongside live process control, independent monitoring and bounded retention. The draft supersedes the earlier read-only scope. The proposed checks can miss two violations of explicit G13 and G14 guarantees. Both remedies concern check sequencing only. The owner may change Gadren requirements, review records and necessary GWZ-managed locks. All dependencies remain reference-only. No added dependency or infrastructure prerequisite is justified.

## 1. Findings

### [P3-1] PID reuse during confirmation escapes the proposed check

G13 lines 91–97 and 131. Gadren must reject stale targets. A test that substitutes a PID before verification can pass while a confirmed action still targets a replacement process if the original exits during the confirmation dialog. Extend the disposable-process check to replace the target after verification while confirmation is pending. Confirm and assert that the replacement survives and the stale action fails. Leave platform-specific identity binding to implementation.

### [P3-2] New queries on an existing reader escape the expiry check

G14 lines 101–105 and 132. Gadren must exclude expired data from new queries. A reader caching its initial bucket list could safely finish an old query yet return expired data on a fresh query. Newly attached readers would pass the proposed test. Hold the original snapshot across expiry, then issue a fresh query outside that snapshot through the same viewer. Verify safe completion and fresh-query exclusion separately.

## 2. Invariant analysis

G7–G10 distinguish monitor ownership, opt-in installation and visible stream gaps. G12 forbids plaintext fallback during unattended capture and key failures. G13 explicitly rejects escalation and historical actions.

`gyldan-shared` `ad2f2d053b7d7bb9fec9a36ec171c4e9205534fc`, `dev-docs/REQUIREMENTS.md` lines 642–646 and 1169–1171 confirm retained journals. `gyldan-shared-py` `971b47c022e56bbd8777a0de5674968f1858d2c0`, `src/gyldan_shared/core_provider.py` lines 426–428 and `native/core_provider.h` lines 1217–1229 dispatch and close a handle. Neither establishes reclamation. G14 correctly preserves that distinction.

## 3. Risks and next action

Physical budget enforcement with retained journals, platform identity guarantees, credential-store availability and mixed-version recovery remain unverified. Carry the two sequencing cases into acceptance planning. This verdict covers the draft only.
