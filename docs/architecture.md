# Current architecture

GTMFlow serves private, single-owner workspaces. [Technical diagrams and model evidence](technical-reference.md) complement the [release guide](deployment.md).

| Component | Responsibilities |
|---|---|
| Next.js | Account entry, Today, leads, imports, assistant, review, jobs and Insights. The same-origin proxy forwards relative API paths. |
| FastAPI | Session, CSRF and role enforcement. Health, account entry and account options are public. Documentation and business routes require a session. |
| Account service | Password hashing, login throttling, verified registration, account recovery and revocable sessions. A fresh guest account receives isolated sample data. |
| Domain services | Target-based ranking, contact holds, immutable draft revisions, operational reviews and delivery claims. |
| PostgreSQL | Account and session identities, scoped business records, seller revisions, workflow events, durable work queue and Slack history. SQLite supports isolated tests. |
| Worker | Claims scoped work, restores the owner's current role and workspace, commits completed items and takes over expired leases. Unassigned archive jobs stay out of polling. |
| Integrations | Opt-in account mail, hosted generation and planning, confirmed single-lead Slack handoffs. Guests use local templates and simulated Slack. |

## Identity and access

The server resolves an HttpOnly cookie. Authenticated writes require the session CSRF token. Roles limit actions inside the current workspace. A viewer has read access to their own records. A guest can exercise only sample workflows. A private operator can maintain contacts, profiles and approvals. CLI maintenance runs with administrative access.

The authenticated account UUID sets the workspace scope for requests and authorized jobs. Earlier shared business rows are assigned to a separate archive during [migration](workspace-migration.md). Revoking an interactive session ends later requests. Already authorized jobs have their own lifecycle and can be cancelled.

## Workflow boundaries

- CSV checkpoints commit with their corresponding lead changes. Matching contact holds survive reimport.
- Ranking reads the latest result under current target preferences. The inbox filters, sorts and paginates in SQL. Exact draft freshness checks rebuild input hashes in groups.
- New and edited drafts require review. Delivery validates current inputs, seller, approval and contact eligibility. A real Slack send also requires a current preview.
- Worker claims and delivery claims are distinct. Taking over a job does not grant permission to repeat an uncertain Slack post.
- [Metrics](metrics.md) distinguish current leads, draft history, real deliveries, simulations and manually recorded outcomes.
