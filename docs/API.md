# API of Return reason analyzer

Create a key on the account page and send it as `Authorization: Bearer <key>`. Errors have a `code` and a `message` that can be shown to people. A running service describes every field at `/docs`.

| Status | Meaning |
|---|---|
| 202 | Accepted; the result follows in the background |
| 401, 403 | Not signed in, or not allowed |
| 402 | A limit of the plan is reached |
| 404 | Not found, also for things of other customers |
| 409 | Somebody else changed it first |
| 422 | The input cannot be used; the message says why |
| 429 | Too many requests; `Retry-After` says how long to wait |

## Return reason analyzer

| Route | What it does |
|---|---|
| `GET /api/v1/return-reason-analyzer/causes` | The causes a return can have. |
| `GET /api/v1/return-reason-analyzer/datasets` | Your sets of returns, newest first. |
| `POST /api/v1/return-reason-analyzer/datasets` | UTF-8 CSV files, up to 5 MB together. The report is worked out in the background: read the set until its status is no longer `working`. |
| `POST /api/v1/return-reason-analyzer/datasets/sample` | Returns of an invented shop, to try the product with. |
| `GET /api/v1/return-reason-analyzer/datasets/{dataset_id}` | The report of one set: loss per cause, products that stand out, and the state of the AI steps. |
| `DELETE /api/v1/return-reason-analyzer/datasets/{dataset_id}` | Deletes the set with its returns, labels and searches. |
| `GET /api/v1/return-reason-analyzer/datasets/{dataset_id}/returns` | In the order of the file. |
| `PATCH /api/v1/return-reason-analyzer/returns/{row_id}` | The report is worked out again in the background. |
| `POST /api/v1/return-reason-analyzer/datasets/{dataset_id}/labels` | Sends up to 60 unclear notes to the AI. Read the set until `labelling` is false. |
| `POST /api/v1/return-reason-analyzer/datasets/{dataset_id}/brief` | Sends the main figures to the AI. Read the set until `briefing` is false. |
| `POST /api/v1/return-reason-analyzer/datasets/{dataset_id}/searches` | Finds notes by words and by meaning, in the background. |
| `GET /api/v1/return-reason-analyzer/searches/{search_id}` | The notes that were found. Read it until the status is no longer `working`. |

## Sign in

| Route | What it does |
|---|---|
| `POST /api/v1/auth/register` | Create an account and an organization. Always answers the same, also when the address is known. |
| `POST /api/v1/auth/verify` | Confirm an email address with the token from the message. |
| `POST /api/v1/auth/login` | Sign in and get the session cookie. |
| `POST /api/v1/auth/logout` | End this session. |
| `POST /api/v1/auth/request-reset` | Send a link for a new password, if the account exists. |
| `POST /api/v1/auth/reset` | Choose a new password with the token from the message. Ends every session. |
| `POST /api/v1/auth/accept-invitation` | Join an organization with the token from the invitation. |

## Account

| Route | What it does |
|---|---|
| `GET /api/v1/account/me` | Who is signed in, and for which organization. |
| `GET /api/v1/account/members` | The people in your organization. |
| `POST /api/v1/account/invitations` | Invite somebody by email. Needs the admin role. |
| `DELETE /api/v1/account/members/{user_id}` | Remove somebody from your organization. Needs the admin role. |
| `GET /api/v1/account/api-keys` | Your organization's API keys, without the keys themselves. |
| `POST /api/v1/account/api-keys` | Create a key for your own programs. It is shown only once. |
| `DELETE /api/v1/account/api-keys/{key_id}` | Make a key useless at once. |
| `GET /api/v1/account/ai-usage` | AI cost of your organization this month, and its limit. |
| `GET /api/v1/account/history` | The latest 100 changes to members, keys and plan. |
| `GET /api/v1/products` | The products of this service. |
