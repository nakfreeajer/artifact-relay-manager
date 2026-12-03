# Agent Workflow

## Roles
Human Owner: final authority.

Architect-Curator: architecture, bounded milestone design, independent review and official knowledge preservation.

Executor: bounded repository inspection, implementation, testing and evidence production.

Artifact Relay Manager: transport infrastructure only.

## Worktree startup
Run:

```bash
python tools/bootstrap_agent_work.py
```

Raw working evidence:
- `.agent-work/transcripts/architect/`
- `.agent-work/transcripts/executor/`
- `.agent-work/reports/architect/`
- `.agent-work/reports/executor/`
- `.agent-work/milestones/`
- `.agent-work/artifacts/`

Bounded publication:
- `.agent-work/bridge/outbox/`
- `.agent-work/bridge/readback/`

## Scope rule
One bounded milestone at a time. New ideas do not automatically expand active implementation scope.

## Evidence rule
Executor claims are not acceptance. Preserve exact hashes, byte lengths, repository identity and validation evidence.


## AMO v5.2 operating contract

Apply the Human-approved AMO v5.2 adoption in AGENTS.md. Extend existing milestone records with repository authority, candidate preservation, bounded publication grants, portable evidence, workspace disposition and asset closure. Independently verify these obligations before dependent successors. Preserve the historical STOP and all ARM-specific approval gates. Full prompts and reports remain in Drive; GitHub is primary for accepted implementation and technical evidence. ARM remains metadata-only transport infrastructure, not a workflow authority. Manual enforcement applies until Q52 qualification is verified.
