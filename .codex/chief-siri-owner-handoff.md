# Chief Siri owner handoff

## Verify the hidden Chrome route

1. Reconnect Chrome Control in the owner's personal Chrome using the existing extension entry. Preserve its site access settings. Check the registered personal status for protocol 2 and implementation 1.2.0.
2. The exact synthetic fixture is `https://127.0.0.1:44673/chief-siri-fixture`. The owner can start `node .codex/chief-siri-fixture.mjs` with a PEM bundle for `127.0.0.1` on private stdin. Chrome must already trust the TLS certificate. Run the synthetic tests with their process-local trust if suitable TLS is unavailable. Preserve browser trust and site permissions.
3. After the owner approves that exact URL and its site access, append it as the second argument in this worktree's MCP registration and start a fresh registration session. The checked-in configuration is unbound. The owner can then enter the normal locked, DP-1-off state. Call the registered status tool before the one-shot preparation. Preparation requires the signed window and the expected top-frame fixture marker. If preparation is uncertain, inspect with the owner before retrying.

## Read billing and hand off issuance

1. In the owner's signed-in personal Chrome, use OpenAI Platform **Settings → Organization → Billing → Overview**. Read the credit balance as displayed, with currency, organization-level scope, and the observation time. Share those fields only in the approved private Chief receipt.
2. In **Settings → Project → API Keys**, confirm the exact owner-authorized organization and dedicated Siri project. Inspect the key list for a prior Siri key. Resolve an ambiguous project or existing key with Chief before continuing. In **Create new secret key**, choose **Restricted**, enable only Decisions **Write** (`api.decisions.write` for `POST /v1/decisions`), and confirm the remaining permissions are **None**. The intended model is `gpt-6-luna`. If the UI cannot express that scope, stop before creating a key.
3. Prepare the local hidden prompt using the **Owner intake from the desktop** section of the Ash Piper contract at `/home/martins/projects/piper/worktrees/chief-siri/docs/provider-admin-contract.md`. The fixed remote command is `/usr/bin/node /home/martins/projects/piper/deploy/current/bin/piper-provision.mjs intake-chief-siri openai-key`. Use the contract's owner SSH and private-stdin procedure.
4. End all automation and observation of the owner tab, terminal, and clipboard before the owner clicks **Create secret key**. The owner completes the one-time transfer directly to the hidden Piper prompt under the contract's clipboard privacy rules. If those rules cannot be met, stop before creation. Share only the expected receipt `{name: providers.openai.chief-siri.api_key, status: created}` after the helper returns it. If the result is uncertain, verify slot metadata through the builder before another issuance.

The worktree MCP exposes synthetic fixture preparation only. The OpenAI account and the Piper intake are owner operations. Chief validates the existing preview after an intake receipt. Household and fallback actions remain on hold.
