# Monday Order Automation

Weekly automation that turns the Monday orders email into rows on a Google Sheet, with one human approval click. Implements the PRD in this repo.

```
Gmail (Mon ~07:30)
   │  GitHub Actions cron (Mon 14:00 + 15:00 UTC, DST-safe)
   ▼
Fetch · Parse XLSX/CSV · Claude normalize → confidence per row
   ▼
Pending tab (high+medium)   ·   Manual Fix tab (low)
   ▼
Approval email → click Approve / Reject
   ▼
Apps Script webhook · verify HMAC · move rows · write Audit Log
```

## Layout

```
order-automation/
├── pyproject.toml              # Python package definition
├── config/
│   └── config.example.yaml     # operator-editable; copy to config.yaml
├── src/order_automation/
│   ├── main.py                 # weekly entry point — fetch → parse → normalize → stage → email
│   ├── heartbeat.py            # Mon 12:00 verifier — alerts if main job is silent
│   ├── config.py               # YAML + env-var loader (pydantic models)
│   ├── google_auth.py          # OAuth refresh-token credentials for Gmail + Sheets
│   ├── gmail_client.py         # find unprocessed email, label it, send mail
│   ├── parser.py               # XLSX/CSV → schema-agnostic raw rows
│   ├── normalizer.py           # Claude API call + JSON-shape validation
│   ├── sheets_client.py        # Pending/Orders/Manual Fix/Audit Log I/O
│   └── approval.py             # HMAC token sign/verify + approval-email composer
├── webhook/
│   ├── apps-script.gs          # Apps Script webhook (deploy as Web App)
│   └── README.md               # webhook deploy instructions
├── tests/                      # pure-logic unit tests
└── ../.github/workflows/
    ├── monday-orders.yml       # weekly run (Mon 14:00 + 15:00 UTC)
    └── heartbeat.yml           # heartbeat (Mon 18:00 + 19:00 UTC)
```

## One-time setup

### 1. Make a Google Cloud project for OAuth

1. Console → new project → enable **Gmail API** and **Google Sheets API**.
2. **OAuth consent screen** → External, your email as test user.
3. **Credentials → Create OAuth client ID → Desktop app**. Save the client id + secret.
4. Run a one-time auth script to mint a refresh token:

   ```bash
   pip install google-auth-oauthlib
   python -c "
   from google_auth_oauthlib.flow import InstalledAppFlow
   from order_automation.google_auth import SCOPES
   flow = InstalledAppFlow.from_client_config({
       'installed': {
           'client_id': 'YOUR_CLIENT_ID',
           'client_secret': 'YOUR_CLIENT_SECRET',
           'auth_uri': 'https://accounts.google.com/o/oauth2/auth',
           'token_uri': 'https://oauth2.googleapis.com/token',
           'redirect_uris': ['http://localhost'],
       }
   }, SCOPES)
   creds = flow.run_local_server(port=0)
   print('REFRESH TOKEN:', creds.refresh_token)
   "
   ```

   Save the printed refresh token — that's `GOOGLE_OAUTH_REFRESH_TOKEN`.

### 2. Generate a signing secret

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

This is your `APPROVAL_SIGNING_SECRET`. The Python signer and the Apps Script webhook must share it byte-for-byte.

### 3. Get an Anthropic API key

[console.anthropic.com](https://console.anthropic.com/) → API Keys. Set a $5/month budget alert (NFR cost cap). Save as `ANTHROPIC_API_KEY`.

### 4. Set up the Google Sheet

Create a sheet (any layout). The first run will create the four tabs (`Pending`, `Orders`, `Manual Fix`, `Audit Log`) and write headers automatically. Copy the spreadsheet ID from its URL into `config.yaml`.

### 5. Configure

Copy `config/config.example.yaml` → `config/config.yaml` and fill in:
- `operator.email`, `operator.timezone`
- `gmail.sender_pattern`, `gmail.subject_pattern`
- `sheet.spreadsheet_id`
- `sheet.schema` — the columns you want in the Orders tab (any order, any names; the LLM will be told to map to these field names exactly)

### 6. Local dry run

```bash
cd order-automation
pip install -e ".[dev]"
export ANTHROPIC_API_KEY=...
export GOOGLE_OAUTH_CLIENT_ID=...
export GOOGLE_OAUTH_CLIENT_SECRET=...
export GOOGLE_OAUTH_REFRESH_TOKEN=...
export APPROVAL_SIGNING_SECRET=...
run-monday-orders --dry-run
```

This will fetch the email, parse it, call Claude, and print the normalized rows — without writing to the sheet or sending mail. Great for validating the schema and confidence bands.

### 7. Deploy the approval webhook

See `webhook/README.md`. Paste the deployed URL into `config/config.yaml` → `approval.webhook_url`.

### 8. Wire up GitHub Actions

In your repo: **Settings → Secrets and variables → Actions** → add:

| Secret name | Value |
| --- | --- |
| `ANTHROPIC_API_KEY` | from step 3 |
| `GOOGLE_OAUTH_CLIENT_ID` | from step 1 |
| `GOOGLE_OAUTH_CLIENT_SECRET` | from step 1 |
| `GOOGLE_OAUTH_REFRESH_TOKEN` | from step 1 |
| `APPROVAL_SIGNING_SECRET` | from step 2 (must match Apps Script Script Property) |
| `ORDER_AUTOMATION_CONFIG` | the entire contents of `config/config.yaml` |

The workflows in `.github/workflows/` run automatically on the schedule. To verify, trigger `Monday Orders` from the Actions tab with `dry_run=true` first.

## Operations

### Weekly flow (Chrysti's view)

1. Mon ~08:00 the source email arrives.
2. Mon 08:00 (DST-safe) the cron fires. Within ~10 minutes you receive an approval email titled `[Orders] Approve weekly batch — N high, M medium, K low`.
3. Open the email, scan the table, click **Approve all** or **Reject all**.
4. Browser confirms `Approved N rows for run <id>` (or rejection). The Orders tab is updated.
5. Done — under 60 seconds.

### Confidence bands

| Band | Threshold | Where it lands |
| --- | --- | --- |
| High | ≥ 0.85 | Pending → Orders on Approve |
| Medium | 0.60–0.84 | Pending → Orders on Approve (visible in approval email with explicit confidence) |
| Low | < 0.60 | Auto-routed to Manual Fix immediately, never appears in approval email |

Tune the thresholds in `config.yaml → confidence.*`.

### Audit Log

Every action writes a row to the `Audit Log` tab: timestamp (UTC), run_id, action, row_count, source email message id, file SHA-256, notes. This is also what the heartbeat reads to verify the main job ran.

Audit actions you'll see:
- `staged` — main job staged rows in Pending and sent the approval email.
- `approval_email_sent` — duplicate of the above for clarity.
- `approved_via_webhook` / `rejected_via_webhook` — operator clicked.
- `dry_run` — `--dry-run` invocation.
- `no_email_found` — main job ran but no matching email was in inbox.
- `no_attachments` / `no_parseable_attachments` — email arrived but the file was unusable.
- `fetch_failed` / `normalization_failed` — error path, alert email also sent.
- `approval_email_skipped` — Phase 1 mode (webhook URL not yet configured).

### Common runbook items

**OAuth refresh token revoked.** Symptom: `monday-orders` workflow fails with "invalid_grant". Re-run step 1.4 to mint a new refresh token, update `GOOGLE_OAUTH_REFRESH_TOKEN` in GitHub secrets.

**Sender renamed the subject line.** The Gmail query falls back to sender-only if the subject filter yields zero hits. If the sender domain itself changes, update `gmail.sender_pattern` in `ORDER_AUTOMATION_CONFIG` secret.

**Approval email lost in spam.** Whitelist `your-google-account@gmail.com` (the operator's own account, since the job sends from your authenticated user). Keep an eye out for the 5pm Tuesday reminder if you don't see Monday's email.

**Anthropic outage.** Normalizer retries with exponential backoff (5s → 120s, 4 attempts). If still failing, `normalization_failed` audit + alert email tells you to do manual entry this week. The processed-label is NOT applied so re-running the workflow on a healthy day will pick up the same email.

**Rotate the signing secret.** Update `APPROVAL_SIGNING_SECRET` in *both* GitHub Actions secrets *and* the Apps Script Script Properties. In-flight tokens become invalid — easiest fix is to re-run the workflow.

### Rolling back

PRD §12. To stop the automation: **Actions tab → Monday Orders → ⋯ → Disable workflow**. Source emails continue to arrive untouched. Historical Audit Log is preserved.

## Defaults chosen for V1 (PRD §13 open questions)

These were picked to keep V1 buildable without operator input. Override in `config.yaml` once confirmed:

| Open question | Default chosen | Override in |
| --- | --- | --- |
| Sender + subject pattern | left blank — must be filled before first run | `config.yaml → gmail.*` |
| Sheet schema | 7-field example schema (order_date, customer_name, customer_email, sku, quantity, ship_date, notes) | `config.yaml → sheet.schema` |
| Alert channel | Email only (sent via Gmail API as the authenticated user) | hardcoded; extend `gmail_client.send_html_email` if Slack/SMS needed |
| Operator timezone | America/Denver (cron runs at both MDT and MST UTC offsets to absorb DST) | `config.yaml → operator.timezone` and the cron expressions in `.github/workflows/*.yml` |
| Webhook host | Google Apps Script bound to the Sheet (zero infra) | swap with a Cloudflare Worker — same token contract, see `webhook/README.md` |

## Tests

```bash
cd order-automation
pip install -e ".[dev]"
pytest
```

The unit tests cover the pieces that don't require Gmail/Sheets/Anthropic credentials: token signing/verification, attachment parsing, and Claude response validation. Integration testing happens by running `--dry-run` against real credentials in step 6.

## Cost & latency budget (PRD §6)

- Anthropic: ~6k input tokens × ~2k output tokens × 4 weeks ≈ well under $5/month at Sonnet 4.6 pricing. Per-run cap of 50k tokens enforced before the API call.
- Hosting: GitHub Actions free tier (≈3 min/week × 4 = 12 min/month, vs. 2000 min free).
- Latency: Email → approval email target <10 min. Real-world budget: 90s parse + 30s LLM + 10s sheet write + cron jitter.
