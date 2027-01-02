# Account mail, model providers and Slack

See the [environment template](../backend/.env.example). Store credentials in backend service settings. The guest demo uses local planning and drafting templates with simulated delivery, independent of private-account configuration.

## Account mail

Use a verified sender and an SMTP service supporting STARTTLS. Configure the API as follows, replacing the example host and email with your service values. Supply the username and password through secret storage if the server requires authentication.

```dotenv
SESSION_COOKIE_SECURE=true
ALLOW_TEST_EMAIL=false
SELF_SIGNUP_ENABLED=true
SELF_SIGNUP_ROLE=operator
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_STARTTLS=true
EMAIL_FROM=accounts@example.com
```

With a nonempty `SMTP_USERNAME`, the API logs in using `SMTP_PASSWORD`. If `EMAIL_FROM` is blank, the username supplies the sender address. Set a valid sender explicitly when the username is an API identifier. This client uses SMTP with optional STARTTLS. It has a 15-second connection timeout. Missing host or sender disables production registration and password recovery. `GET /api/auth/options` reports configured availability. Test delivery separately because configuration alone cannot establish inbox receipt.

Verification and password recovery use separate six-digit codes with a ten-minute lifetime, five failed attempts and a 60-second resend cooldown. Password recovery is available to verified accounts with mail enabled, even if new sign-ups are closed. A successful reset revokes prior sessions. A recovery request has a generic response to preserve account privacy.

For an isolated HTTP localhost test only, leave `SMTP_HOST` empty, set `SESSION_COOKIE_SECURE=false` and explicitly set `ALLOW_TEST_EMAIL=true`. Codes then appear in the API terminal. An SMTP outage never triggers this mode. Account mail does not send outreach to prospects.

## Model providers

| Intended behavior | Backend settings |
|---|---|
| Local templates and rule-based planning | `USE_MOCK_AI=true`, the default |
| Private OpenAI drafting | `USE_MOCK_AI=false`, `AI_PROVIDER=openai`, `OPENAI_API_KEY` |
| Private LoRA drafting | `USE_MOCK_AI=false`, `AI_PROVIDER=qwen3-4b-lora-v1`, `LORA_INFERENCE_BASE_URL`, matching `LORA_SERVED_MODEL` and any required `LORA_INFERENCE_API_KEY` |
| Private OpenAI planning | `USE_MOCK_AI=false`, `AGENT_PROVIDER=openai`, `OPENAI_API_KEY`, optionally `AGENT_MODEL` (default `gpt-4o-mini`) |

Planning defaults to `AGENT_PROVIDER=mock`. Setting `USE_MOCK_AI=false` also enables the configured drafting provider. External providers may receive matching lead records and seller context and may charge per request. The LoRA client uses a configurable 120-second timeout. `LORA_FALLBACK_TO_MOCK=true` permits templates when the availability probe fails. A failed generation after a successful probe is reported as an error. Check `/api/ai/status` and `/api/assistant/status` separately.

## Slack incoming webhook

The only real route is a confirmed individual handoff for one authorized private operator workspace using a non-demo seller. Configure all five values.

| Variable | Meaning |
|---|---|
| `SLACK_WORKSPACE_ID` | The GTMFlow operator's workspace UUID, equal to their user ID. This is distinct from a Slack team ID. |
| `SLACK_WEBHOOK_URL` | Secret incoming webhook at `https://hooks.slack.com/services/…` |
| `SLACK_WORKSPACE_NAME` | Display name of the Slack destination configured on that webhook |
| `SLACK_CHANNEL_NAME` | Channel label, for example `#sales-review` |
| `PUBLIC_APP_URL` | Public HTTPS frontend origin, for example `https://crm.example.com`, without a path, query or credentials |

Verify the labels against the actual webhook. They are operator-supplied labels. The webhook determines where the message goes. Incomplete configuration, another workspace, a demo seller or a guest uses simulation. A simulated success never proves that Slack received a message.

1. Rank the lead and approve the current exact draft. Blocked contacts and incomplete imports cannot be routed.
2. `GET /api/leads/{id}/push-preview` returns the exact text, mode, destination, review URL when configured, approved output ID, content hash and preview hash. Review contact data and destination before confirming.
3. `POST /api/leads/{id}/push` with `preview_hash` from the preview. For non-Hot leads the preview also requires explicit `force=true`. Changes to the approval, ranking, message or destination require a fresh preview. Batch and worker calls cannot send real Slack messages.
4. A committed claim precedes transport. A repeated confirmed real delivery returns the stored result. Explicit legacy repeat simulations stay local. A definitely failed attempt can be tried again deliberately. An unknown outcome blocks further sends, even after revising the draft.
5. Check the channel before using `POST /api/pushes/{id}/resolve` with `resolution` set to `confirmed_delivered` or `confirmed_not_delivered`. Resolution records a finding and does not dispatch a message. Incorrectly declaring a delivered message absent can cause a duplicate.

See [technical diagrams](technical-reference.md#slack-delivery-ledger) and [metrics definitions](metrics.md).
