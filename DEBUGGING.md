# Debugging Guide — WhatsApp AI Employee OS

## 1. Follow one message

### 1.1 How it flows
1. Meta sends `POST /webhook`.
2. The HMAC signature (`X-Hub-Signature-256`) is checked. Failure returns 401 and tries to log an `auth_failure` security event.
3. The payload is validated (422 if invalid).
4. Delivery statuses update `messages.status`. They only move forward (`sent → delivered → read`); `failed` is terminal, never overwrites `read`, and a real failed transition logs a `provider_fail` security event.
5. The business is matched by `phone_number_id`. If no row matches but it equals `WA_PHONE_NUMBER_ID`, the first business is used. Otherwise the message is skipped.
6. Customer and conversation are found or created.
7. The message is inserted. A repeated `wa_message_id` logs `inbox duplicate` and creates no job.
8. A `pending` job is created, the transaction commits and 200 is returned.
9. A background task runs the worker.

### 1.2 What the worker does
- Takes a per-customer Postgres advisory lock, so one customer's turns run in order.
- Groups quick back-to-back messages (0.9 s debounce, 3 s maximum wait, up to 10).
- Checks, in order: STOP/opt-out first (even during a human pause), then auto-resume of an `ai_disabled` pause, human pause, AI toggle, daily cap.
- Runs list-pagination taps directly, otherwise the agent.
- Sends the reply and closes the job.

### 1.3 Stage-by-stage logs

Find where the chain stops. Logs are mostly `print` lines; webhook lines end with a `(<ms>ms)` timing, worker lines often start with `job_id=<n>`.

| Stage | Log to look for | If missing or failing |
|---|---|---|
| Arrival | `webhook received` | Check Meta callback URL, subscription, ngrok/Render |
| Signature | `hmac ok` / `hmac fail`, then `response sent 401` | Check `WA_APP_SECRET` |
| Storage | `inbox saved msg_id=...` / `inbox duplicate` | Check business match and DB connection |
| Response | `response sent 200` | Commit has a 3 s timeout; check DB latency |
| State | `state load checkpointer=Postgres` | `MemorySaver fallback` means state will not survive a restart |
| LLM | `llm call end ... status=ok` | `llm timeout` or `provider_fail`: check keys and quota |
| Grounding | `grounding_check=pass` | `block invented=[...]`: see section 3 |
| Send | `send ok` | `send fail`: check access token and allowed recipient |

## 2. Bot does not reply

Run these read-only queries (`docker-compose exec postgres psql -U wa_user -d whatsapp_ai`):

```sql
SELECT id, status, attempts, last_error, locked_at, updated_at
FROM jobs ORDER BY id DESC LIMIT 10;

SELECT id, customer_id, status, last_inbound_at
FROM conversations ORDER BY last_inbound_at DESC NULLS LAST LIMIT 10;

SELECT conversation_id, reason, summary, created_at
FROM handoffs WHERE status = 'open' ORDER BY id DESC;

SELECT conversation_id, direction, type, status, created_at
FROM messages ORDER BY id DESC LIMIT 20;
```

| What you see | Meaning | Action |
|---|---|---|
| No new job | Webhook did not store the message | Check section 1; `phone_number_id` must match the business |
| `pending` | Not processed yet | Check server logs for worker errors |
| `processing` for over 5 minutes | Stuck worker | The next inbound webhook returns it to `pending` |
| `failed` | Processing error | Read `last_error` |
| `skipped` | Deliberately not processed | Check AI-enabled setting and `last_error` |
| Conversation is `human` | Bot is paused | Resolve the handoff from the dashboard |

## 3. Handoff reasons

| `reason` | Check first |
|---|---|
| `unknown_price` | Is the service `live` in `services`? |
| `grounding_fail` | Which number was not returned by a tool? |
| `rag_miss` | Is the document indexed? Is Qdrant up? |
| `provider_fail` | LLM/provider keys, quota, timeout. Any provider exception (not only all-providers-failed) ends in this handoff — the turn never crashes |
| `unclear` | The customer's actual message |
| `ai_disabled` | AI toggle in Settings |
| `complaint`, `customer_request` | Usually intended behaviour |
| `rag_miss`, `rate_limit` | Allowed for the LLM's `request_handoff` tool only — deterministic code never sets them. The daily cap creates a `rate_limit` security event, not a handoff |

Never fix a grounding failure by turning the check off. Fix the data or the tool output.

## 4. Other common problems

| Area | Check |
|---|---|
| Wrong date or time | Timezone is Asia/Kolkata; test the parser in `app/services/slots.py` |
| Slot not offered | Closed day, lead time, buffer, staff and existing appointments |
| Voice note fails | `SARVAM_API_KEY`, `ffmpeg`, `job_id=... tts fail` / `wa_send_voice fail` logs |
| FAQ answers wrong | `documents.status`, then `..\.venv\Scripts\python.exe scripts\ingest_kb.py` (local only — it seeds demo data, reindexes Qdrant and writes proof files) |
| Delivery failed | `wa delivery failed` log and `security_events` |

## 5. Limits and timers

| Item | Value | Debugging effect |
|---|---|---|
| Daily cap per customer | 50 turns (UTC date, so it resets at 05:30 IST) | Fixed "limit reached" reply and a `rate_limit` event |
| Stuck job | `processing` over 5 minutes | Reset only when another inbound webhook runs the sweep |
| LLM timeout | 20 s per provider call (1 retry, then fallback provider); 25 s for the whole agent turn; 45 s for the graph invoke | `llm timeout` log |
| Free-form send window | 24 h after the last inbound message | Outside it, the send is guarded |
| Voice reply | 300 characters | Longer replies keep price/date/time sentences whole; only filler is trimmed |

## 6. Job `last_error` values

| Value | Meaning |
|---|---|
| `paused_human` | Conversation was with a human. Requeued when the handoff is resolved |
| `ai_disabled` | AI toggle was off. A handoff is opened; requeued when AI is turned on |
| `coalesced_into_<id>` | Not an error: answered together with job `<id>` (these jobs end as `done`, not `skipped`) |

Only `skipped` jobs are requeued. `done` and `failed` jobs are never replayed by the requeue function.

## 7. Scenario walkthroughs

### 7.1 "Customer sent a message, nothing came back"
1. No `webhook received`: check the callback URL, webhook subscription and whether the server is awake.
2. `hmac fail`: wrong `WA_APP_SECRET`.
3. No `inbox saved`: look for `inbox duplicate`, or a `phone_number_id` mismatch.
4. Job `skipped`: read `last_error` (section 6).
5. Job `done` but nothing on the phone: check the outbound row in `messages` and the `send fail` log.

### 7.2 "Bot keeps handing off"
```sql
SELECT reason, count(*) FROM handoffs
WHERE created_at > now() - interval '1 day'
GROUP BY reason ORDER BY 2 DESC;
```
Take the most frequent reason to section 3.

### 7.3 "Booking did not happen"
```sql
SELECT * FROM appointments ORDER BY id DESC LIMIT 5;
```
Check that the customer confirmed, the slot was still free, and the customer has no overlapping booking. Then run `python -m pytest tests/test_booking.py -v`.

### 7.4 "Price is wrong"
```sql
SELECT * FROM services ORDER BY business_id, id;
```
Only `status = 'live'` rows are the truth. A `draft` price from a PDF is not live until the Admin confirms it.

### 7.5 "Same reply twice"
```sql
SELECT id, wa_message_id, direction, body, created_at
FROM messages ORDER BY id DESC LIMIT 10;
```
Two inbound IDs mean the customer sent two messages. One inbound and two outbound rows point to the job being processed twice: check `jobs.attempts`.

### 7.6 Security events
```sql
SELECT event_type, severity, details, created_at
FROM security_events ORDER BY id DESC LIMIT 20;
```
Types the code creates today: `auth_failure`, `rate_limit`, `injection_attempt`, `grounding_fail`, `window_violation`, `provider_fail`, `approval_decided`, `owner_alert`. The database also allows `idempotency_collision`, `price_draft_confirmed` and `business_type_changed`, but no code emits them yet — seeing one means something else wrote it.

## 8. Local tools

```powershell
docker-compose ps                      # are Postgres and Qdrant up?
docker-compose logs -f postgres
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
curl http://127.0.0.1:8000/health      # check "commit" on a deployment
..\.venv\Scripts\python.exe -m alembic current   # applied migration
..\.venv\Scripts\python.exe -m alembic heads     # latest migration in code
..\.venv\Scripts\python.exe -m pytest -x -vv -s -k <name>   # stop at first failure, show prints
```

- `/docs` works locally and is disabled in production.
- `POST /chat/stream` tests the agent without WhatsApp; it needs an admin login (30 requests/hour per admin).
- If `alembic current` differs from `alembic heads`, run `alembic upgrade head` (check `DATABASE_URL` first).

## 9. Reset scripts

> ⚠️ These change data. Check `DATABASE_URL` first.

- `..\.venv\Scripts\python.exe scripts\reset_conversation.py <wa_id>`: resets one customer (open handoffs resolved, conversation back to `bot`). Always pass the number; without it the script uses a built-in default test number.
- `..\.venv\Scripts\python.exe scripts\resume_bot.py`: resumes **every** paused conversation and resolves **every** open handoff. Avoid on production.

## 10. Debugging routine

1. Reproduce and note the time, message and `job_id`.
2. Find the failing stage (section 1).
3. Check the database state (section 2).
4. Write a failing test, then fix.
5. Run that test. After a fix, retest only the tests that failed; run the full suite once, after the failures pass.

Never paste tokens, phone numbers or customer messages into issues or chat.

*Last updated: 21 December 2026*
