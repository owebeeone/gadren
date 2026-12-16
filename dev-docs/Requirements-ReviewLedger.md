# Gadren requirements · review checkpoint

**Accepted for draft-stage requirements only on 16 December 2026.**
[Consistency](Requirements-ReviewConsistency-1.md) and
[Safety](Requirements-ReviewSafety-1.md) both returned **GO** for the
[requirements](REQUIREMENTS.md) at the same revision.

| Accepted object | Revision |
| --- | --- |
| Gadren | `1bd12f753e369a88c661b91e78420fb53a9ef0cd` |
| Requirements blob | `e2e8147112a02e124865118810d8fc70785c7ff5` |
| grip-pyrolyze-wz | `7d7813ca034728470db6755bfd10eadf512c8cd6` |

The subsequent evidence commit adds this ledger and the two focused
reports. The accepted requirements bytes stay unchanged.

## Verdict history

Two independent reviewers assessed the same [operator brief](Requirements-ReviewBrief.md)
under the [Consistency](Requirements-PromptConsistency.md) and
[Safety](Requirements-PromptSafety.md) mandates. Both considered technical
feasibility, scope and the need for any prerequisite. This draft establishes
no CLI or API freeze.

| Phase | Consistency | Safety | Owner decision |
| --- | --- | --- | --- |
| Initial draft `b2251e746f5308682942769f44703f384c17ea7e` | [NO-GO](Requirements-ReviewConsistency.md), one P2 | [GO](Requirements-ReviewSafety.md), two P3 | NO-GO. One [merged remediation plan](Requirements-RemPlan.md). |
| Focused re-review of the accepted object | GO, P2-1 closed | GO, P3-1 and P3-2 closed | GO. No new findings. |

The initial reviews found distinct defects. Neither reviewer reported a
new architectural root. The same reviewers independently retraced their
cases after one document patch. No open findings or known escaped defects
at this checkpoint.

- **Consistency P2-1.** G2 covers plugin actions and lifecycle as well as
  views. Running unchanged on two providers cannot excuse toolkit branches.
- **Safety P3-1.** The G13 check now replaces the target while confirmation
  is pending and requires the replacement to survive.
- **Safety P3-2.** G14 distinguishes finishing a held snapshot from issuing
  a fresh query through the same viewer after expiry.

## Evidence and limits

The owner compared the two original drafts byte for byte and checked the
committed diff against the plan. Pandoc parsed the Markdown as GFM.
Relative links resolved, and the acceptance table covers G1 through G14.
The requirements pass Git whitespace checks. The original verbatim reports
retain six Markdown hard breaks that Git flags as trailing spaces.

Only Gadren documentation and corresponding GWZ lock records changed.
No runtime tests, installations, release or deployment were part of this gate.

## Decisions still open

- Monitor startup, duplicate handling, version mismatches and remote action
  authorisation and transport.
- Representative benchmark workloads and accounting across remote hosts.
  Platform qualification and the one-core budgets still need measurements.
- Retention boundaries, late samples, recovery and accounting for pinned
  data and retained journals. SHR-72 and handle closure leave physical
  reclamation unproven. Validate expiry with concurrent readers and measure
  storage separately before promising a disk bound.

These items remain open for later design and verification. This review
authorises no implementation or dependency changes.
