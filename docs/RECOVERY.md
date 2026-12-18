# Artifact Relay Manager — portable recovery guide

This is preservation-only recovery documentation. It does not reset a STOP, authorize implementation, qualify production behavior, or establish production Orchestrator qualification.

## Repository, source baseline, and accepted checkpoint

Repository: `nakfreeajer/artifact-relay-manager` (public). Clone `https://github.com/nakfreeajer/artifact-relay-manager.git`.

- Historical default source baseline: `main` at `e722101f6f440593d90cf33b4a8103181f61828c`, retaining the ARM Charter v1.0-RC1 state.
- Active Human-directed v2 metadata-only governance/development ref: `arm-v2-amov5-agents-lock-1a` at `94e6b744611f5bfe34e4841d341b9fb0ee83e3d3`.
- Separately named accepted checkpoint: M03.R2 at `9a5990226ffb8d6c05d232bfb4d01e5fdbe3f484`. Do not infer that it makes the historical main revision the accepted aggregate v2 HEAD.
- M06 Stage 1 simulated/offline source lineage: `arm-v2-m06s1-simulated-e2e-offline-1a` at `f64d3b5a649dd7c95a2f66e4e1c6b6f6d7ac06b2`. Its simulated qualification is not evidence of live-provider access.

Preserved, unaccepted candidates remain separate:

- CORE-07 outbound source: `preservation/20261217-core07-outbound-source` at `6ee452ea2e2f77536ff0c850eb73cc4c47ca0f8d`.
- D27 retention candidate: `preservation/20261217-d27-retention-candidate` at `0a1121db56d816f4730cdd681f12733221aa8928`.
- M02d historical UI candidate: `preservation/20261217-m02d-history-ui-candidate` at `bfa80a400bcdf400d5d0dc31ac846e6c0d47e857`.
- Earlier preservation recovery guide: `preservation/20261217-recovery-guide` at `f28a02c1b32e60500b04df58c33d6fd28e1701a0`.
- Documentation preservation destination: `preservation/20261218-portable-recovery`. This is a recovery-documentation ref, not an accepted development state.

ARM-OBJ-001 v1.0 remains unchanged. The Human-approved canonical section governs despite the enclosing document's DRAFT title. The Human-directed v2 metadata-only objective controls active development on the v2 ref; historical main retains v1.0-RC1 until separately authorized integration. Do not merge these states or imply an aggregate accepted development HEAD.

## Limited provider evidence and its boundaries

M06 Stage 1 was simulated/offline qualification; it did not establish live provider access. The separately recorded `RELAY.GDRIVE.AUTH.LIVE.1A` evidence is a bounded read-only live Google Drive qualification for a deliberately designated test artifact. Later `RELAY.WINDOWS.USERHOST.LIVE.1A` evidence records a temporary, manually started, two-cycle task-context run: it read that approved test artifact, delivered to a local loopback mock Watcher, and deduplicated the second observation. No production Watcher delivery, Drive mutation, production Orchestrator qualification, or general unattended operation was established. The provider evidence is limited to the authorized test artifact and the mock recipient. See the private recovery register for authorized evidence references; do not publish private evidence or artifact details here.

## Replacement-laptop setup limits

Windows 10/11 and Git for Windows are documented. `requirements-gdrive-auth.txt` declares `google-auth>=2.29.0` and `google-auth-oauthlib>=1.2.0`; Python minor version and exact dependency versions are not pinned and there is no lockfile. A replacement setup is therefore not fully reproducible. Credentials, DPAPI state, and browser state must be provisioned independently by the Human. Do not install dependencies or access credentials as part of this preservation guide.

## Recovery steps

1. Clone the repository and verify the remote identity and historical `main` SHA above.
2. Fetch `arm-v2-amov5-agents-lock-1a` separately when reviewing the active v2 governance/development state.
3. Fetch each preservation branch separately and verify its full commit SHA before review. Do not merge candidates without separate authorization.
4. Recover original dirty worktrees, ignored evidence, and candidate bundles only through the verified owner-controlled encrypted archive. The private recovery register contains its retrieval reference, hashes, and recovery instructions. Use the Human-controlled decryption process and verify the archive manifest and bundle refs. Do not restore credentials.

## Governance and next legal action

Preserve support STOP `TRIGGERED`, exact support count `UNCERTAIN`, CORE checkpoint `OVERDUE`, M02.1D `PARKED`, D27 `FROZEN`, F47 `BLOCKED_PREFLIGHT`, F48 `PENDING`, and Q52-01 through Q52-08 `PENDING`. CORE-07 is historical preservation material. Current action: HOLD for the existing Human/Architect governance and obligation decision. No live Drive operation, OAuth access, outbound delivery, Orchestrator integration, Scheduler/service operation, deployment, implementation, or test execution is authorized by this guide.

The repository clone and listed refs were previously verified. No dependency was installed and no project test or live operation was run for this documentation work. A clean clone does not establish runtime reproducibility or production qualification.

Keep credentials, private identifiers, and raw restricted evidence in owner-controlled secure storage, outside this public repository.
