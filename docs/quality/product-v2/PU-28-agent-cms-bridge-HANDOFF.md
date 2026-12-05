# PU-28-agent-cms-bridge handoff

Owner BACKEND; **IMPLEMENTED_UNREVIEWED**, local and uncommitted. Base `96bd940f1c37558f3421161a98a0cb163778a163`. Stop: **PU-28-agent-cms-bridge_HANDOFF_READY**.

## Delivered

- `scripts/cms_bridge.py`: standard-library HTTPS CLI, offline review by default, interactive existing-account/MFA login or explicit process environment, in-memory cookies, CSRF refresh after login and before writes, restricted origin/paths, redirects rejected, reviewed If-Match preserved, first-error stop without retry, hash-pinned PDF multipart upload, completed-operation receipts after partial failure.
- `tests/test_cms_bridge.py`: origin/path validation, offline preflight, explicit apply, stale-write stop, hash mismatch, redirects, error redaction, CSRF rotation and real Django session/TOTP/content lifecycle integration.
- [Operator/agent instructions](../../operations/AGENT-CMS-BRIDGE.md). Prepared six draft-create and three approved-PDF upload operations live in the ROOT portfolio refresh package, owned by PU-27.

No runtime Django code, API schema, migration, permission, credential, remote service, HTTP listener, SSH configuration or product deployment changed. This is a CLI channel; no claim that an MCP server was installed. It uses existing CMS privileges and does not mint machine credentials or inspect browser cookies.

## Verification

- Initial test run failed on missing `scripts.cms_bridge`, before implementation.
- Focused suite: **20 passed**, including real Django email/password + TOTP login with CSRF enforcement, draft create, If-Match update, stale conflict rejection, published-list draft exclusion and actual multipart PDF upload with Persian title/MIME/byte-size checks. Earlier integration-harness failures were corrected (email identity, actual TOTP device and forwarding If-Match); no server behavior was changed to make them pass.
- Ruff on both new Python files: passed.
- Both prepared plans: `review_only`; all nine operations and three PDF hashes validate offline. No remote mutation.
- Live `--doctor`: health 200; EN and FA project APIs 200; anonymous admin identity 401.

Full backend regression suite: **1373 passed in 54.61s**. Product runtime source was unchanged.

Canonical plan validator: structure and 119 local links passed for 85 tasks; existing acceptance remains STALE (18 defects across 10 packets, 44 drifted files). Diagnostic output was redirected outside Git; original canonical reconciliation bytes were preserved. No acceptance rebaseline.

## Live access / publication

The actual SPA sign-in route is `/admin/sign-in`. A fresh browser reload at that route returns HTML 200 but both the main JS and CSS fail with `ERR_CONNECTION_CLOSED`; empty root, no usable form. Python HTTPS can retrieve the same assets, so the lower-level network/proxy/edge cause remains unresolved. Owner screenshots independently show closed staff-login connectivity. No working authenticated CMS session or existing password/OTP was supplied to this CLI. Do not ask for those values in chat.

SSH retry still times out during banner exchange. No stale staging command, upload, persistent CMS content update, publication transition, commit, push, merge, production build or runner activation occurred. Actual production content remains unchanged by this work. A successful future CMS write still requires publication-job/public-page/download-hash verification; runner activation cannot be bootstrapped from an unauthenticated client.

Limits: per-invocation authentication, no saved sessions; no automatic remote rollback across a batch; ambiguous network write outcomes require inspection before retry. Generic draft creation does not author StoryDocument/case-study relations. Local CLI capability is not owner acceptance or production readiness.
