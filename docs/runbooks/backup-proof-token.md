# The backup check's GitHub token (Decision #515)

Every day at 05:00 UTC the app asks GitHub whether the weekly offsite restore proof passed
(`backup-drill`). Asked without a token, it shares 60 requests an hour with everyone on
Railway's outbound address, and on 28 Nov GitHub refused it. With a token the limit is
5,000 an hour and is the app's own. Until the token is set, or while GitHub cannot be read,
the check relies on the last proof it verified itself, up to that proof's eight days.

## Craig's steps

Never paste the token into a chat, a commit or a PR.

**A. Make the token.** On GitHub, open your profile picture, then **Settings** →
**Developer settings** → **Personal access tokens** → **Fine-grained tokens** →
**Generate new token**:

1. **Token name:** `garmin-coach backup check`
2. **Expiration:** one year.
3. **Resource owner:** `CraigR973`
4. **Repository access:** **Public repositories**. GitHub lets every token read public
   repositories, so this one can read nothing private and change nothing.
5. **Permissions:** none. Leave every one at "No access".
6. **Generate token**, then copy it.

**B. Railway.** After 11:00 London (a variable change redeploys the app), on the `api`
service open **Variables** and add `BACKUP_PROOF_GITHUB_TOKEN` with the token as its value.
Press **Deploy** if Railway shows it as waiting.

**C. Tell the session.** It re-runs the check once inside the container and confirms that
GitHub answered (a success with no `carried_forward`), or reports the code below.

## What each reason means

The check never logs or emails a response body, a header or the token, only these codes:

| Code | What happened | What the app does |
|---|---|---|
| `rate_limited` | GitHub's limit was used up | relies on the last proof, quietly |
| `github_unreachable` | a network fault or timeout | relies on the last proof, quietly |
| `github_error` | GitHub answered 5xx | relies on the last proof, quietly |
| `token_rejected` | the token expired or was revoked | relies on it, and emails Craig once a day |
| `forbidden` | GitHub refused the request | relies on it, and emails Craig once a day |
| `not_found` | the workflow or the repository moved | relies on it, and emails Craig once a day |
| `bad_response`, `unexpected_status` | GitHub's answer changed | relies on it, and emails Craig once a day |

If no proof the check has verified is inside its eight days, it fails, emails Craig with the
code and shows `failing:backup-drill` and `backup_restore_unproved` on `/health/jobs`. A
proof GitHub can show us to have failed, or to be missing or stale, is a verified answer and
still fails at once: nothing is carried past it.

## Renewal

GitHub emails Craig before the token expires. When it has, the daily email says
`offsite_proof_token_rejected`; make a new token as in A and replace the variable as in B.
