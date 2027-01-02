# Insights and metrics

`GET /api/metrics/dashboard` is scoped to the signed-in workspace. The dashboard separates current lead state from draft and delivery history. Percentages return zero when the denominator is empty.

## Current lead state

The active lead count excludes archived and deleted records. `total_leads_processed` counts leads with a current ranking, including those with insufficient evidence. Hot, Warm and Cold counts use the [current target profile](scoring-model.md). Re-ranking never counts one lead twice. Coverage is processed leads divided by active leads. Missing data rate counts leads missing an email address or website.

Each lead can contribute at most one current operational draft to `lead_counts`. Approved includes currently applicable approvals, including those delivered or simulated. `sent` counts real handoffs and `simulated` counts local handoffs. A superseded draft stays in history.

Contacted, replied and converted are manual events counted once per active lead. The reply rate divides the number of contacted leads with a reply at or after contact by the number contacted. Approving a draft or notifying Slack does not record prospect contact.

## Draft and delivery history

### Outreach review

**Cohort.** operational outreach drafts, meaning `ai_outputs` with `output_type='outreach_email'` and `purpose='operational'`. Each is counted once. Human-edited revisions are included, since each is its own draft needing its own review; annotation candidates are excluded. Each draft is classified by its **latest operational review**, ordered by `created_at` then `id` (the ordering the approval gate uses).

| Field | Formula | Notes |
|---|---|---|
| `outreach_generated` | drafts in the cohort | |
| `outreach_approved` | drafts whose latest review is `approved` | approve → reject → approve on one draft counts as 1 |
| `outreach_rejected` | drafts whose latest review is `rejected` | |
| `outreach_pending_review` | drafts with no review | approved + rejected + pending = generated |
| `approval_rate` | `approved / generated × 100` | Never above 100% by construction, not by clamping. |
| `reviewed_approval_rate` | `approved / (approved + rejected) × 100` | Share approved among drafts that were decided. |
| `approval_events`, `rejection_events` | raw `outreach_approved` / `outreach_rejected` events | **Audit only**; the history is never rewritten. |

Before Phase 11, `approved` counted events and `generated` counted every outreach row, including annotation candidates. Repeated decisions could therefore push the rate past 100% (audit E.1).

### Push delivery

| Field | Formula | Notes |
|---|---|---|
| `leads_pushed` | `COUNT(*) FROM integration_pushes WHERE status IN ('success','mock_success')` | **Row count.** A lead pushed twice contributes 2. |
| `unique_leads_pushed` | `COUNT(DISTINCT lead_id) FROM integration_pushes WHERE status IN (...)` | **Distinct leads.** Pushed twice still counts as 1. |
| `push_success_rate` | `successful_rows / total_push_rows × 100` | |
| `failed_push_count` | `COUNT(*) FROM integration_pushes WHERE status='failed'` | Definitely not delivered. |
| `push_unknown_count` | rows with `status='unknown'` | May have reached Slack; never resent automatically (see `docs/integrations.md`). |
| `push_pending_count` | rows with `status='pending'` | A claim in progress. |
| `real_messages_delivered` | delivered rows in real mode | Messages that actually left this app. |
| `mock_messages_delivered` | delivered rows in mock mode | Never left the app. |

The two push counters are deliberate. `leads_pushed` is the audit count, how many Slack messages have we sent? `unique_leads_pushed` is the ops count, how many leads have been delivered at least once? Use the real and mock breakdowns to separate actual Slack activity from simulations.

### Estimated time saved

| Field | Formula | Notes |
|---|---|---|
| `estimated_time_saved_minutes` | `total_leads_processed × 5` | The 5-minute constant lives in `backend/app/services/metrics.py` as `MINUTES_SAVED_PER_PROCESSED_LEAD`. |
| `estimated_time_saved_hours` | `minutes / 60`, rounded 2dp | |

This estimate assumes five minutes per processed lead. The software does not measure actual time saved.

### Mock versus real (Phase 11)

Two independent dimensions, each broken down into `mock`, `real` and `unknown`. Each breakdown sums to the matching top-level totals.

- `generation_by_mode`: which generator wrote each draft in the approval cohort. `model_used='mock'` is mock; any recorded real model is real; unrecorded is `unknown`. A human revision takes the mode of the draft it revises. Per mode: drafts generated, approved, rejected, pending review, and approval rate.
- `delivery_by_mode`: which Slack webhook an attempt used, from the `delivery_mode` recorded at claim time. For rows from before Phase 11, `mock_success` means mock and `success` means real; a legacy `failed` row is `unknown`. Per mode: attempts, delivered, unique leads delivered, failed, outcome unknown, pending, and success rate.
- `data_mode`: `empty`, `mock_only`, `real_only` or `mixed`. The dashboard shows a banner saying so.

See the [metrics service](../backend/app/services/metrics.py) for formulas and [delivery guide](integrations.md#slack-incoming-webhook) for uncertain outcomes.
