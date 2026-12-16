# Gadren Design · controlling brief

**Gate.** Draft-stage review of the entire [Gadren Design](GadrenDesign.md),
including its phased implementation plan. Both independent reviewers use
the same checkpoint and operator instructions. A GO covers this document
only. It grants no implementation authority.

## Authority

- [Accepted requirements](REQUIREMENTS.md), G1–G14. The [prior ledger](Requirements-ReviewLedger.md)
  identifies the accepted requirements blob. The product discussion is
  recorded in [the earlier brief](Requirements-ReviewBrief.md). Its prior
  task boundaries applied to that earlier review.
- The operator now requests one readable design, with implementation
  planning inside it. Bundle platform-specific capture plugins in the
  base Gadren wheels. Exclude separately installed third-party capture
  plugins. Keep Python Gryth UI plugins independently extensible and
  toolkit-independent. Prefer C++ and the CPython stable ABI with a 3.12
  baseline as an approach to test. No performance guarantee follows.
- Use a full snapshot on connection, then incremental updates. New
  processes send complete available details, existing ones send changed
  metrics and details, exits send exit events. Explain identity, availability,
  epochs, ordering, gaps, stale batches, resynchronisation and reconnect.
  Include a worked example. Explain batching and lifecycle, TAUT messages,
  roles, versioning, failure and proposed remote controls. Separate real
  dependency capabilities from candidate contracts.
- Cover machine, session and monitor ownership, all modes, SSH, Gyldan
  schema, live queries through GRIP to both tools, metadata protection,
  process safety and independent retention. Keep reclamation uncertainty
  explicit. Probe supported routes before proposing dependency work.
- For each phase identify deliverables, scope, dependencies, decisions,
  risks and measurable exit checks tied to requirements. Preserve open
  choices. Include CPU goals, platform qualification and optional features.

## Scope amendment

The operator subsequently approved a full review-loop gate for the completed
design and plan, with local commits for the checkpoint, brief, review records,
bounded in-document remediation and necessary GWZ lock updates. This replaces
the initial restriction on review and commits. No application work, installs,
changes to dependencies, requirements or prior evidence, pushes, publication
or deployment. The scaffold is a prototype. Review feasibility and interface
shape on both axes. Open choices and missing implementation alone do not
block the draft.

## Reference snapshots

| Repository | Read-only revision |
| --- | --- |
| Gadren prototype and accepted requirements | `c685daa2f1da673c88fbebc9ccc8a44fb3cbc482` |
| pyrolyze-gryth | `c6fa2957c6ab464f36d0ac605a5120d663ed2392` |
| taut | `fcfbe0cfface9241c2b68542973936a166a0c8bc` |
| taut-shape-py | `f86f0e9fa793e4ce5576706f25868ece84337687` |
| gyldan-shared | `ad2f2d053b7d7bb9fec9a36ec171c4e9205534fc` |
| gyldan-shared-py | `971b47c022e56bbd8777a0de5674968f1858d2c0` |
