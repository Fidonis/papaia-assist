# Change proposals for other repositories

Other repositories are not modified. Each change this module needs elsewhere is
written up here as a proposal (German) plus, where the change is small enough to
state exactly, a patch file that applies to the named commit of the target
repository. A proposal counts as **not accepted** until the owner of the target
repository decides; code that needs it sits behind a switch named after the
proposal.

| Proposal | Target | Patch | Switch | Status |
|---|---|---|---|---|
| [flow 0001](papaia-flow/0001-governance-role-for-modules.md) | papaia-flow `fe5c678` | yes (`--check` passed) | `ASSIST_GOVERNANCE_FLOW` | not accepted |
| [flow 0002](papaia-flow/0002-approval-paths-and-effect-classes.md) | papaia-flow `fe5c678` | no | `ASSIST_FLOW_*` | not accepted |
| [flow 0003](papaia-flow/0003-mail-provider.md) | papaia-flow `fe5c678` | no | `ASSIST_MAIL_INGEST_LOCAL` (on until accepted) | not accepted |
| [flow 0004](papaia-flow/0004-exchange-policy-only-for-flow-clients.md) | papaia-flow `64c8b3e` | no | – (realm setup only) | not accepted |
| [flow 0005](papaia-flow/0005-claim-mapping-test-clock.md) | papaia-flow `1a0c743` | yes (`--check` passed) | – (tests only) | not accepted |
| [flow 0006](papaia-flow/0006-name-of-the-trigger-in-the-start-event.md) | papaia-flow `64c8b3e` | no | – | not accepted |
| [flow 0007](papaia-flow/0007-list-tasks-over-the-tool-endpoint.md) | papaia-flow `64c8b3e` | no | – | not accepted |
| [flow 0008](papaia-flow/0008-notification-webhook-contract.md) | papaia-flow `70080a3` | no | – | applied in Flow (`3a3e258`, Flow ADR 0120), merged to Flow's `main` by pull request #1 (`e9fab23`) |
| [papaia 0001](papaia/0001-assist-profile-and-realm-policy.md) | papaia `717dc5b` | no | – | withdrawn: the assistant ships as the add-on `deploy/papaia-addon/`; clients and roles come from the realm sync of the core |
| [papaia 0003](papaia/0003-directory-of-tool-servers.md) | papaia `717dc5b` | no | – | not accepted |
| [papaia 0004](papaia/0004-personal-settings-of-assist.md) | papaia `717dc5b` | no | – | taken up on the local core branch `feat/personal-settings` (`b24f31a`), not merged |
| [papaia 0005](papaia/0005-pki-request-of-the-assist-profile.md) | papaia (after CORE-P02) | no | `PAPAIA_PKI_DIR` | taken up: `pki:` of the add-on manifest (generation 11) |
| [papaia 0006](papaia/0006-isolated-reader-network-of-an-add-on.md) | papaia `releases/1.10.0` (generation 12) | no | – | taken up: `networks.isolated` of the add-on manifest (generation 16, ADR 0064) |
| [knowledge-map 0001](papaia-knowledge-map/0001-assistant-entries-from-providers.md) | papaia-knowledge-map `f62ec8c` | no | `ASSIST_KM_PROVIDER` | not accepted |
