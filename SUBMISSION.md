# KitProof | Dumroo Problem 2

KitProof turns a natural-language school-supply request into the cheapest basket that meets the interpreted quantities, budget and available stock. A Next.js dashboard shows assignments, decisions and receipts. A FastAPI service runs the three agents in one Python process and records events and reputation in SQLite. Bo searches a separate fictional marketplace over HTTP. In the recorded demo, local Qwen interpreted a misspelled request and KitProof verified four notebooks and six pens for **₹128 under ₹150**.

| Agent | Responsibility |
|---|---|
| Mira · Coordinator | Selects eligible partners by capability, permission, distinct ownership and reputation. |
| Bo · Optimizer | Uses local Qwen to interpret the list, searches the marketplace and proposes a basket. |
| Cy · Packer | Looks up product prices and stock again and signs the receipt. Python verifies the result. |

### Security checks

All three attack commands and **60 regression tests passed**. The attacks use a fixed four-pupil task and the same signed dispatcher. Python checks the slip and all 32 possible baskets.

| Attack | Countermeasure and recorded result |
|---|---|
| Impersonation | Pinned Ed25519 keys identify the signer. Mallory claimed to be Bo and fell **50 → 35** once. Bo stayed at **50**. Replays, cross-run reuse and tampering were rejected. |
| Fake reviews | Ten accounts posted 20 signed reviews with zero score weight. Permissions blocked an agent-created sham job. Repeating verified work earned no extra points. Ace stayed at **55**, and the reviewers stayed at **50**. |
| Bad work | Eight submissions were rejected, including wrong prices, missing pupils or supplies, invented or insufficient stock, and false completion. Pack E passed the basic checks but cost **₹39.01** versus **₹39.00** for C+D. Only the signer lost **15** once per case, with no reward. The valid control awarded **+5** to each contributor. |

Verified work earns **+5 per contributor** once per problem. The backend requires an operator token for Start and Stop. Stop blocks later writes and awards to that run. It may leave inference running and cannot undo committed work.

### Bonus and limits

Codex suggested a stockout preview during the one-paisa case. Removing C in a read-only preview makes E the cheapest at ₹39.01 without changing the order or scores.

Public registration, process isolation and key recovery were left out to keep the local demo small. The agents share one trusted host. A stolen signing key can authorize fresh actions, and the operator token proves possession only. The verifier trusts marketplace data and the interpreted list. It accepts correct copied work and can verify a basket for a misread request.

### AI use and my contribution

- I used Codex for implementation, debugging, UI/UX and testing. Local Qwen2.5 interpreted shopping requests.
- I personally designed Particle Atlas and supplied it as the dashboard's visual reference. I also provided realistic typos and informal requests after the system struggled with spellings like `notbook`.
- I identified two Qwen reliability issues. It treated the budget in `2 NOTEBOOK LIMIT 100` as another quantity and sometimes duplicated products. I required explicit quantities and budgets to be preserved independently of model predictions.
- I rejected aggressive fuzzy matching after “market” matched “marker”. We kept conservative, catalog-backed corrections and asked for clarification when a request was ambiguous.
- Codex's first browser test triggered Stop on stale activity. We corrected it to clear old activity and confirm the current assignment before testing Stop.
- The initial code lacked restrictive permissions at creation for keys and operator tokens. We strengthened secret-file creation, added regression coverage and clarified rejection reasons.
- I prioritized deterministic verification and independent marketplace lookups for prices, quantities and completion claims.
