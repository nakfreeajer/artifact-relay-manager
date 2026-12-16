# ARM laptop-independent recovery and preservation guide

## Repository and governance

Canonical repository: `nakfreeajer/artifact-relay-manager` (public). Accepted current primary baseline: `main` at `e722101f6f440593d90cf33b4a8103181f61828c`. The designated AMO v5.2 governance branch is `arm-v2-amov5-agents-lock-1a` at `94e6b744611f5bfe34e4841d341b9fb0ee83e3d3`; the published S2F revision `651e9a84d5d12b0742c0501ce39a4336f5ee10ed` is preserved in its history. Do not treat the governance branch as a product acceptance branch.

ARM-OBJ-001 v1.0 / Charter v1.0-RC1 remains the permanent product authority. The v2.0 roadmap draft is not an approved amendment. Preservation commits below are not implementation acceptance, milestone advancement, qualification, or release. Historical state remains: support STOP `TRIGGERED`, exact count `UNCERTAIN`, five-milestone CORE checkpoint `OVERDUE`, M02.1D `PARKED`, D27 `FROZEN`, F47 `BLOCKED_PREFLIGHT`, F48 `PENDING`, and Q52-01 through Q52-08 pending. Do not reset counters or restart stopped work. Live Drive, OAuth/DPAPI credential access, outbound publishing, Orchestrator integration, Scheduler/service/UserHost operations, and deployment require their existing separate approvals.

## Preservation-only refs

The following preservation branches retain unaccepted local source snapshots. Do not merge them into `main` or interpret them as accepted capabilities. Their full commit, parent, tree, and changed-path identities are recorded in the separate preservation handover and archive manifest.

- `preservation/20261217-core07-outbound-source` — `6ee452ea2e2f77536ff0c850eb73cc4c47ca0f8d`, parent `e722101f6f440593d90cf33b4a8103181f61828c`, tree `368eb752d8a371412f5c492ae33b00994d00c672`; source and synthetic tests from the uncommitted outbound draft; no live upload was run and the existing OAuth scope remains read-only.
- `preservation/20261217-d27-retention-candidate` — `0a1121db56d816f4730cdd681f12733221aa8928`, parent `f64d3b5a649dd7c95a2f66e4e1c6b6f6d7ac06b2`, tree `894ed3eee2814b92c4d16efc8d311316f1221b44`; source and tests retained while D27 remains frozen; accompanying evidence/docs are encrypted-only.
- `preservation/20261217-m02d-history-ui-candidate` — `bfa80a400bcdf400d5d0dc31ac846e6c0d47e857`, parent `f64d3b5a649dd7c95a2f66e4e1c6b6f6d7ac06b2`, tree `0e02eb20741bc1fbf20301b2d045afa357fd185b`; UI source and offline synthetic CLI/test fixtures; M02.1D remains parked.
- `preservation/20261217-recovery-guide` — this recovery record, based on the accepted `main` revision.

## Fresh machine setup

1. Install Git for Windows and a compatible Python runtime on Windows 10/11. The repository does not pin a Python minor version. Existing tracked requirements are `requirements-gdrive-auth.txt` with `google-auth>=2.29.0` and `google-auth-oauthlib>=1.2.0`; no dependency lockfile was found. For future authorized local development, review the exact requirements first and use the repository instructions. No dependencies were installed for this preservation.
2. Clone the repository and check out `main` at the authorized accepted revision. Verify repository identity, branch and commit before working.
3. Obtain Google Drive credentials independently through the approved owner-controlled process. Do not copy OAuth client secrets, refresh/access tokens, DPAPI material, browser state, or global credential stores from the old machine. The accepted read scope is `drive.readonly`; the outbound candidate does not grant scope expansion or qualify writes.
4. Configure project-specific registry/configuration from documented templates and owner-provided values. Preserve path portability; do not carry over machine-local state by copying `%LOCALAPPDATA%` or `.agent-work` wholesale.
5. Recover candidate branches only when needed for preservation review, checking their exact ref and SHA. Preserve branches separately; never infer merge, runtime, release or production authority from their availability.

## Restricted supplementary archive

Original worktree evidence, the exact shared Git metadata/object store, dirty working files excluded from publication, and all ten identified ignored `.agent-work/milestones` evidence directories (eight on the main checkout and the D27 and M02.1D worktrees) are preserved in `ARM_Original_Preservation_20261217.zip.gpg` in the approved owner-only AMO recovery Drive folder. Use the matching preservation handover for the Drive file ID, ciphertext/plaintext SHA256, and decryption/reassembly instructions. Verify the ciphertext before decryption, then verify every manifest entry and bundle ref. Never store the encryption passphrase in this repository or archive manifest.

## Recovery limits

The working source history is recoverable from the published refs and verified bundle. No complete historical local cache or runtime qualification is claimed. The archive retains original ignored evidence and dirty files; do not restore old credentials or production state. The separate four-file charter bootstrap is not reopened by this preservation work.

