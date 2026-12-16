# Gadren requirements · verdict merge and remediation plan

**Draft checkpoint** `b2251e746f5308682942769f44703f384c17ea7e` in Gadren,
locked by `6963b110c83ef872be3d181e84e871294fa0d9e0` in grip-pyrolyze-wz.

[Consistency](Requirements-ReviewConsistency.md) returned **NO-GO**.
[Safety](Requirements-ReviewSafety.md) returned **GO**. The merged draft
verdict is **NO-GO** pending P2-1. No common defect surfaced independently.
Both reviews distinguish logical expiry from physical reclamation.

The [operator brief](Requirements-ReviewBrief.md) explicitly requires
provider-independent plugins. Draft G3 covered views but left action and
lifecycle code unspecified. Gryth documents portable registration and also
permits overrides (`pyrolyze-gryth`, `README.md` line 44 at
`c6fa2957c6ab464f36d0ac605a5120d663ed2392`). Gadren owns this obligation.
The blocking finding is supported and needs no dependency change.

## Round 1 · one document patch

| Finding | Disposition | Closure test on revised text |
| --- | --- | --- |
| Consistency P2-1 | Restore provider independence in G2 and check both plugins, including actions and lifecycle. | Trace an unchanged view with Qt/Tk branches in plugin logic. The criteria must reject it even when two provider runs succeed. |
| Safety P3-1 | Extend the proposed G13 scenario in the same patch. | Replace the verified target during confirmation. The stale action must fail and the replacement survive. |
| Safety P3-2 | Extend the proposed G14 scenario in the same patch. | Hold a snapshot through expiry. Its query can finish safely, but a fresh query by that same viewer outside the snapshot must exclude expired data. |

The two P3s refine existing checks and do not gate acceptance. No change
to architecture, interfaces, platform assumptions or scope. The same two
reviewers will retrace their own cases against the corrected draft.
