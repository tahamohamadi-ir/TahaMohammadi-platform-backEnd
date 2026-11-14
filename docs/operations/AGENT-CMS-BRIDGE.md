# Agent CMS bridge — HTTPS, without SSH

This local Python CLI consumes the site's **existing** authenticated API. It installs nothing on the server, opens no port, creates no account and changes no authentication policy. It is a command-line channel, not a newly deployed MCP server.

From this repository:

```powershell
uv run python scripts/cms_bridge.py --doctor
uv run python scripts/cms_bridge.py --plan ../Docs/01-product/portfolio-refresh-2026-10-23/CMS-CREATE-DRAFTS.plan.json
uv run python scripts/cms_bridge.py --get /content/schema --interactive
```

The last command prompts for the existing CMS **email**, password and current authenticator/recovery code. Password and OTP entry are hidden. Protected CMS operations require an existing verified MFA session; a password-only login does not grant access. Never paste credentials into agent chat, command arguments, tracked files or receipts. `TAHA_CMS_USERNAME`, `TAHA_CMS_PASSWORD`, `TAHA_CMS_OTP` may instead be supplied explicitly by an existing trusted process/secret manager; the bridge does not search for them in files or browsers. Cookies remain in memory for that invocation; it does not persist passwords or sessions. Browser sign-in does not authenticate this independent CLI.

## Review and execution

Plan format:

```json
{"operations":[{"method":"PUT","path":"/content/project/7","ifMatch":"2026-10-23T16:00:00Z","body":{"title":"Reviewed title"}}]}
```

The ID and timestamp above are a **syntax example**, not live record identifiers. Read the actual object first. Paths are relative to `/api/v1/admin`, restricted to the owner HTTPS origin. There are no delete/user-management/internal-runner operations. The schema read is the authority for deployed writable fields. Additional locale/site/publication-job endpoints can legitimately return 404 when local code is ahead of production; do not interpret a local contract as deployed support.

`--plan` alone checks every operation and each PDF hash, and makes **zero network requests**. `--apply --interactive` additionally authenticates and executes. Example for the prepared PDF upload plan:

```powershell
uv run python scripts/cms_bridge.py --plan ../Docs/01-product/portfolio-refresh-2026-10-23/CMS-UPLOAD-CVS.plan.json --apply --interactive
```

This uploads only the three hash-pinned approved PDFs. Use returned real media IDs and current site `updatedAt` to author a **separate** partial settings update. Do not invent media IDs or clear other slots. The desktop ADaMS PDF is the owner-approved original; the two website masters are new outputs. Private master sources, the admissions screenshot and the employer book/data are not in this plan.

Before applying the draft-create plan, read **all pages** of each locale's project list and resolve slug matches. Existing records must be updated by actual ID with a reviewed If-Match, not duplicated. The prepared six records are drafts; the generic `methodsSummary` contains the complete authored text, but StoryDocument and typed case-study relations still need existing CMS authoring. Read schema/details before that authoring. For a stale revision, read the current record and reconcile; the bridge never automatically replaces If-Match.

The bridge stops on the first failure and emits prior completed receipts. A batch is **not** a database transaction. A lost HTTP response can mean the write happened: inspect before retrying. Do not blindly replay create/upload operations or an entire partially completed plan. Receipts may contain private CMS text/preview URLs; keep them outside Git and public artifacts.

## Publication and rebuild are separate

Use an explicit content lifecycle transition only after saving and checking the draft in both locales. Check `/publication-jobs` and its returned real UUIDs when the deployed backend supports it. A CMS 2xx, queued job, upload or local build does not prove the public static site changed. A configured publication runner still must build and promote the release; if that runner is missing/off, initial activation requires authenticated host-provider/console access. The bridge cannot install a server component through an unconfigured publication job.

Verify final public pages, CV download bytes/hash, locale parity and job artifact revision. Keep rollback evidence; never reuse the deleted staging deployment. No automatic job retries, unsigned rebuild triggers, machine secrets or arbitrary remote commands are exposed by this tool.

## Current access diagnosis — 2026-10-23

The deployed SPA route is `/admin/sign-in`; `/admin/login` is unmatched. Even at the correct route, browser network evidence shows the main JavaScript and stylesheet fail with `ERR_CONNECTION_CLOSED`, leaving an empty root. Independent HTTPS requests can retrieve both assets and anonymous health/public APIs; authenticated APIs correctly return 401. The underlying network/proxy/edge cause is not yet isolated. Do not disable TLS, MFA or Cloudflare to guess at it. SSH at the recorded host times out during banner exchange before authentication. Server topology and runner configuration remain unverified.
