# Generated endpoint inventory

Status: source-generated-unaccepted. Do not implement against this file until the endpoint-access fixtures and contract acceptance are complete.

| Surface | Method | Path | Summary |
|---|---|---|---|
| public | POST | `/api/account/access/check` | Batch-check access decisions |
| public | DELETE | `/api/account/avatar` | Remove the member's avatar |
| public | POST | `/api/account/avatar` | Upload and sanitize a member avatar |
| public | POST | `/api/account/close` | Close and anonymize the member's own account |
| public | GET | `/api/account/csrf` | Set the CSRF cookie for member requests |
| public | POST | `/api/account/email` | Ask to move the account to a new address |
| public | POST | `/api/account/email/confirm` | Confirm a new email address |
| public | GET | `/api/account/entitlements` | Member's groups and entitlements |
| public | GET | `/api/account/export` | Everything the platform holds about the member |
| public | POST | `/api/account/learning/claim-sync` | Claim an anonymous progress code |
| public | POST | `/api/account/learning/enroll` | Enroll in a published course |
| public | GET | `/api/account/learning/enrollments` | The member's course enrollments |
| public | GET | `/api/account/learning/progress-detail` | Per-course completed lessons, quiz scores and continue link |
| public | POST | `/api/account/learning/unenroll` | Archive a course enrollment |
| public | POST | `/api/account/login` | Sign a member in |
| public | POST | `/api/account/logout` | Sign a member out |
| public | GET | `/api/account/me` | The signed-in member's account |
| public | PATCH | `/api/account/me` | Update the member's own profile |
| public | POST | `/api/account/password` | Change the member's own password |
| public | POST | `/api/account/password/reset` | Ask for a password-reset link |
| public | POST | `/api/account/password/reset/confirm` | Set a new password from a link |
| public | GET | `/api/account/private-catalog` | Restricted items unlocked for the authenticated member |
| public | GET | `/api/account/progress` | Read the member's learning document |
| public | PUT | `/api/account/progress` | Replace the member's learning document |
| public | GET | `/api/account/promos/mine` | Personal promo codes owned by member |
| public | POST | `/api/account/promos/redeem` | Redeem a voucher, invite or grant code |
| public | POST | `/api/account/promos/validate` | Preview a discount code |
| public | GET | `/api/account/referrals` | Member referral code, links and stats |
| public | POST | `/api/account/register` | Register a member account |
| public | GET | `/api/account/rewards` | Reward points wallet, rules, catalog & history |
| public | POST | `/api/account/rewards/{slug}/redeem` | Redeem a reward catalog item with verified points |
| public | POST | `/api/account/verification/resend` | Re-send the verification mail |
| public | POST | `/api/account/verify-email` | Confirm a member email address |
| public | GET | `/api/account/wallet` | Member credit wallet and active valuations |
| public | GET | `/api/account/wallet/ledger` | Paginated credit ledger |
| public | GET | `/api/article-redirects/{locale}` | List article slug redirects for a locale |
| public | GET | `/api/articles/{locale}` | List published articles for a locale (paginated) |
| public | GET | `/api/articles/{locale}/{slug}` | Get one published article by slug |
| public | GET | `/api/atlas/preview` | The draft Knowledge Atlas projection behind a Bearer capability |
| public | GET | `/api/atlas/{locale}` | The active Knowledge Atlas payload for a locale (spec §10.2) |
| public | GET | `/api/books/{locale}` | List published books for a locale (paginated) |
| public | GET | `/api/books/{locale}/{slug}` | Get one published book by slug |
| public | POST | `/api/contact` | Contact form (emailed to owner, not stored). |
| public | GET | `/api/courses/{locale}` | List published courses for a locale (paginated) |
| public | GET | `/api/courses/{locale}/{slug}` | Get one published course by slug |
| public | GET | `/api/creative-works/{locale}` | List published creative works for a locale (paginated) |
| public | GET | `/api/creative-works/{locale}/{slug}` | Get one published creative work by slug |
| public | GET | `/api/creative/{locale}` | List published creative works for a locale (alias of /creative-works/) |
| public | GET | `/api/creative/{locale}/{slug}` | Get one published creative work by slug (alias) |
| public | GET | `/api/downloads/{locale}` | List published downloads for a locale (paginated) |
| public | GET | `/api/downloads/{locale}/{slug}` | Get one published download by slug |
| public | GET | `/api/downloads/{locale}/{slug}/file` | Stream a published public download file (active media only) |
| public | GET | `/api/graph/{locale}` | Active research graph for a locale (nodes + edges, no groups) |
| public | GET | `/api/home-composition/{locale}` | Home composition for a locale (published+visible rows, ordered) |
| public | GET | `/api/landings/{locale}` | List published landing pages for a locale |
| public | GET | `/api/landings/{locale}/{slug}` | Get one published landing page by slug |
| public | GET | `/api/learning/game/{locale}` | Learning game rules, levels and enabled badges for a locale (Learning v2 B4-01) |
| public | POST | `/api/learning/sync` | Store learning progress behind a new random code (Learning v2 P6-06) |
| public | DELETE | `/api/learning/sync/{code}` | Delete synced learning progress (Learning v2 P6-06) |
| public | GET | `/api/learning/sync/{code}` | Read synced learning progress (Learning v2 P6-06) |
| public | PUT | `/api/learning/sync/{code}` | Replace synced learning progress if rev matches (Learning v2 P6-06) |
| public | GET | `/api/media/{media_id}/download` | Download an active media file with ADR-0014 owner access checks |
| public | GET | `/api/members/{handle}` | Opt-in public member profile |
| public | GET | `/api/profiles/{locale}` | List published profile pages for a locale |
| public | GET | `/api/profiles/{locale}/{slug}` | Get one published profile page by slug |
| public | GET | `/api/projects/{locale}` | List published projects shown on /projects/ (paginated) |
| public | GET | `/api/projects/{locale}/{slug}` | Get one published project listed on /projects/ by slug |
| public | GET | `/api/publications/{locale}` | List published publications for a locale (paginated) |
| public | GET | `/api/publications/{locale}/{slug}` | Get one published publication by slug (canonical) |
| public | GET | `/api/research/projects/{locale}` | List published projects for a locale (paginated) |
| public | GET | `/api/research/projects/{locale}/{slug}` | Get one published project by slug |
| public | GET | `/api/research/publications/{locale}` | List published publications for a locale (paginated) |
| public | GET | `/api/research/publications/{locale}/{slug}` | Get one published publication by slug |
| public | GET | `/api/research/statements/{locale}` | List published research statements for a locale |
| public | GET | `/api/research/statements/{locale}/{slug}` | Get one published research statement by slug |
| public | GET | `/api/research/topics/{locale}` | List published research topics for a locale (paginated) |
| public | GET | `/api/research/topics/{locale}/{slug}` | Get one published research topic by slug |
| public | GET | `/api/roadmaps/{locale}` | List published learning roadmaps for a locale (ROADMAP-V1) |
| public | GET | `/api/roadmaps/{locale}/{slug}` | Get one published learning roadmap with links resolved for the locale |
| public | GET | `/api/series/{locale}` | List published series for a locale |
| public | GET | `/api/site` | Public site settings (primaryColor + current CV/resume downloads) |
| public | GET | `/api/tags/{locale}` | List topic tags for a locale |
| public | GET | `/api/talks/{locale}` | List published talks for a locale (paginated) |
| public | GET | `/api/talks/{locale}/{slug}` | Get one published talk by slug |
| public | GET | `/api/teaching/{locale}` | List published teaching courses for a locale (alias of /courses/) |
| public | GET | `/api/teaching/{locale}/{slug}` | Get one published teaching course by slug (alias) |
| public | POST | `/api/v1/analytics/events` | Ingest first-party anonymous aggregate event |
| public | GET | `/api/v1/collections/{locale}` | List published collections for a locale (paginated) |
| public | GET | `/api/v1/collections/{locale}/{slug}` | Get one published collection by slug with ordered items |
| public | GET | `/api/v1/cv/{locale}` | List Public Resumes |
| public | GET | `/api/v1/cv/{locale}/{variant}` | Get Public Resume |
| public | GET | `/api/v1/cv/{locale}/{variant}/export` | Export Public Resume |
| public | GET | `/api/v1/lessons/{locale}` | List published course lessons for a locale |
| public | GET | `/api/v1/lessons/{locale}/bulk` | Return all visible course lessons in one batched request (Wave 2A) |
| public | GET | `/api/v1/lessons/{locale}/{courseSlug}/{lessonSlug}` | Get one published course lesson with ordered neighbors |
| public | GET | `/api/v1/pages/{locale}` | Published pages of a locale |
| public | GET | `/api/v1/pages/{locale}/{slug}` | One published page as ordered sections |
| public | GET | `/api/v1/records/{locale}/resolve` | Resolve published graph record IDs to canonical record descriptors |
| public | GET | `/api/v1/series/{locale}/{slug}` | Get one published series by slug with ordered article items |
| public | GET | `/api/v1/site/{locale}` | Published localized site settings for a locale (fail-closed, no fallback). |
| public | GET | `/api/v1/site/{locale}/journey` | Published career timeline for a locale (fail-closed, no fallback). |
| admin | POST | `/api/v1/admin/access/bulk-entitlements` | Bulk grant or revoke allow/deny entitlements for accounts/groups across targets |
| admin | POST | `/api/v1/admin/access/bulk-policy` | Bulk upsert access policy across multiple targets |
| admin | GET | `/api/v1/admin/access/catalog` | Unified content access catalog across all gated content types |
| admin | GET | `/api/v1/admin/access/groups` | List member groups / cohorts |
| admin | POST | `/api/v1/admin/access/groups` | Create a member group / cohort |
| admin | DELETE | `/api/v1/admin/access/groups/{group_id}` | Delete a member group |
| admin | PATCH | `/api/v1/admin/access/groups/{group_id}` | Update a member group |
| admin | GET | `/api/v1/admin/access/groups/{group_id}/detail` | Detailed view of a group with members and active entitlements |
| admin | POST | `/api/v1/admin/access/groups/{group_id}/entitlements` | Grant an entitlement to a whole group |
| admin | GET | `/api/v1/admin/access/items/{target_type}/{target_key}` | Inspect effective access policy and all direct/inherited entitlements for one item |
| admin | GET | `/api/v1/admin/access/policies` | List access policies |
| admin | POST | `/api/v1/admin/access/policies` | Create or upsert an access policy |
| admin | DELETE | `/api/v1/admin/access/policies/{policy_id}` | Delete an access policy |
| admin | PATCH | `/api/v1/admin/access/policies/{policy_id}` | Update an access policy |
| admin | GET | `/api/v1/admin/access/tree` | Course/chapter/lesson access inheritance tree |
| admin | GET | `/api/v1/admin/analytics` | Retrieve first-party received events report |
| admin | GET | `/api/v1/admin/approval-queue` | Owner approval queue from the imported seed records. |
| admin | GET | `/api/v1/admin/atlas/canonical-candidates` | Canonical Candidates |
| admin | GET | `/api/v1/admin/atlas/node-types` | List Node Types |
| admin | POST | `/api/v1/admin/atlas/node-types` | Create Node Type |
| admin | DELETE | `/api/v1/admin/atlas/node-types/{type_key}` | Delete Node Type |
| admin | PATCH | `/api/v1/admin/atlas/node-types/{type_key}` | Patch Node Type |
| admin | GET | `/api/v1/admin/atlas/relation-types` | List Relation Types |
| admin | POST | `/api/v1/admin/atlas/relation-types` | Create Relation Type |
| admin | DELETE | `/api/v1/admin/atlas/relation-types/{type_key}` | Delete Relation Type |
| admin | PATCH | `/api/v1/admin/atlas/relation-types/{type_key}` | Patch Relation Type |
| admin | GET | `/api/v1/admin/atlas/versions` | List Versions |
| admin | POST | `/api/v1/admin/atlas/versions` | Create Version |
| admin | GET | `/api/v1/admin/atlas/versions/{version_id}` | Version Detail |
| admin | POST | `/api/v1/admin/atlas/versions/{version_id}/activate` | Activate Version Endpoint |
| admin | POST | `/api/v1/admin/atlas/versions/{version_id}/archive` | Archive Version |
| admin | POST | `/api/v1/admin/atlas/versions/{version_id}/clone` | Clone Version Route |
| admin | PUT | `/api/v1/admin/atlas/versions/{version_id}/graph` | Bulk Replace Graph |
| admin | GET | `/api/v1/admin/atlas/versions/{version_id}/groups` | List Groups |
| admin | POST | `/api/v1/admin/atlas/versions/{version_id}/groups` | Create Group |
| admin | DELETE | `/api/v1/admin/atlas/versions/{version_id}/groups/{group_key}` | Delete Group |
| admin | PATCH | `/api/v1/admin/atlas/versions/{version_id}/groups/{group_key}` | Patch Group |
| admin | PUT | `/api/v1/admin/atlas/versions/{version_id}/groups/{group_key}/members` | Replace Group Members |
| admin | POST | `/api/v1/admin/atlas/versions/{version_id}/layout` | Recompute Version Layout |
| admin | GET | `/api/v1/admin/atlas/versions/{version_id}/nodes` | List Nodes |
| admin | POST | `/api/v1/admin/atlas/versions/{version_id}/nodes` | Create Node |
| admin | DELETE | `/api/v1/admin/atlas/versions/{version_id}/nodes/{node_key}` | Delete Node |
| admin | GET | `/api/v1/admin/atlas/versions/{version_id}/nodes/{node_key}` | Get Node |
| admin | PATCH | `/api/v1/admin/atlas/versions/{version_id}/nodes/{node_key}` | Patch Node |
| admin | POST | `/api/v1/admin/atlas/versions/{version_id}/preview-token` | Mint Preview Token |
| admin | GET | `/api/v1/admin/atlas/versions/{version_id}/relations` | List Relations |
| admin | POST | `/api/v1/admin/atlas/versions/{version_id}/relations` | Create Relation |
| admin | DELETE | `/api/v1/admin/atlas/versions/{version_id}/relations/{relation_key}` | Delete Relation |
| admin | PATCH | `/api/v1/admin/atlas/versions/{version_id}/relations/{relation_key}` | Patch Relation |
| admin | GET | `/api/v1/admin/atlas/versions/{version_id}/status` | Version Status |
| admin | GET | `/api/v1/admin/atlas/versions/{version_id}/validate` | Validate Version Endpoint |
| admin | POST | `/api/v1/admin/auth/change-password` | Change the signed-in user's password. |
| admin | GET | `/api/v1/admin/auth/csrf` | Return the CSRF token and ensure the csrftoken cookie is set. |
| admin | POST | `/api/v1/admin/auth/login` | Admin login. |
| admin | POST | `/api/v1/admin/auth/logout` | End the admin session. |
| admin | GET | `/api/v1/admin/auth/me` | Current admin user. |
| admin | POST | `/api/v1/admin/auth/mfa/confirm` | Confirm a pending TOTP device. |
| admin | POST | `/api/v1/admin/auth/mfa/disable` | Disable TOTP and recovery codes. |
| admin | GET | `/api/v1/admin/auth/mfa/recovery-codes` | Pop one-time stashed codes. |
| admin | POST | `/api/v1/admin/auth/mfa/regenerate` | Replace recovery codes. |
| admin | GET | `/api/v1/admin/auth/mfa/status` | TOTP enrollment status. |
| admin | GET | `/api/v1/admin/composition` | List composition pages. |
| admin | POST | `/api/v1/admin/composition` | Create a composition page. |
| admin | GET | `/api/v1/admin/composition/schema` | Composition schema metadata. |
| admin | GET | `/api/v1/admin/composition/{page_id}` | Composition page detail. |
| admin | PUT | `/api/v1/admin/composition/{page_id}` | Replace a composition page (optimistic locking). |
| admin | POST | `/api/v1/admin/content/profile/{id}/sibling-locale` | Create the sibling-locale draft for a profile (G-G). |
| admin | GET | `/api/v1/admin/content/project/{id}/case-media` | List project diagrams and screenshots (Media FKs). |
| admin | GET | `/api/v1/admin/content/project/{id}/case-study` | Get project case study, evidence, collaborators, and funding. |
| admin | PUT | `/api/v1/admin/content/project/{id}/case-study` | Atomically update project case study, evidence, collaborators, and funding. |
| admin | PUT | `/api/v1/admin/content/project/{id}/diagrams/{diagram_id}` | Set diagram Media FK. |
| admin | PUT | `/api/v1/admin/content/project/{id}/screenshots/{screenshot_id}` | Set screenshot Media FK. |
| admin | GET | `/api/v1/admin/content/schema` | Writable-field metadata. |
| admin | GET | `/api/v1/admin/content/{entity}` | List content. |
| admin | POST | `/api/v1/admin/content/{entity}` | Create content. |
| admin | POST | `/api/v1/admin/content/{entity}/bulk-archive` | Bulk-archive content rows (feature-flagged). |
| admin | POST | `/api/v1/admin/content/{entity}/bulk-publish` | Publish many content rows (selected ids, or all drafts in batches). |
| admin | GET | `/api/v1/admin/content/{entity}/{id}` | Content detail with entity-specific fields. |
| admin | PUT | `/api/v1/admin/content/{entity}/{id}` | Update content (optimistic locking). |
| admin | POST | `/api/v1/admin/content/{entity}/{id}/preview-link` | Generate a short-lived public preview share link. |
| admin | GET | `/api/v1/admin/content/{entity}/{id}/revisions` | List immutable content revisions. |
| admin | POST | `/api/v1/admin/content/{entity}/{id}/revisions` | Create an immutable content snapshot. |
| admin | GET | `/api/v1/admin/content/{entity}/{id}/revisions/{revision_id}` | Get an immutable content revision with full snapshot. |
| admin | POST | `/api/v1/admin/content/{entity}/{id}/revisions/{revision_id}/restore` | Restore a revision as draft (never overwrites live published). |
| admin | POST | `/api/v1/admin/content/{entity}/{id}/transition` | Transition content lifecycle state. |
| admin | GET | `/api/v1/admin/courses/{course_id}/enrollments` | Who is enrolled in one course |
| admin | GET | `/api/v1/admin/credits/ledger` | Global credit ledger |
| admin | GET | `/api/v1/admin/credits/rate-cards` | List feature rate cards |
| admin | POST | `/api/v1/admin/credits/rate-cards` | Create a feature rate card |
| admin | DELETE | `/api/v1/admin/credits/rate-cards/{card_id}` | Delete a feature rate card |
| admin | PATCH | `/api/v1/admin/credits/rate-cards/{card_id}` | Update a feature rate card |
| admin | GET | `/api/v1/admin/credits/valuations` | List credit valuations |
| admin | POST | `/api/v1/admin/credits/valuations` | Create a new credit valuation |
| admin | GET | `/api/v1/admin/dashboard/summary` | Action-oriented content counts. |
| admin | GET | `/api/v1/admin/featured` | List featured items. |
| admin | POST | `/api/v1/admin/featured` | Create a featured item. |
| admin | DELETE | `/api/v1/admin/featured/{id}` | Delete a featured item. |
| admin | PUT | `/api/v1/admin/featured/{id}` | Update a featured item (optimistic locking). |
| admin | GET | `/api/v1/admin/graph/validation/{version_id}` | Validator report for one version (no mutation). |
| admin | GET | `/api/v1/admin/graph/versions` | Every graph version with node/edge counts. |
| admin | POST | `/api/v1/admin/graph/versions` | Create an empty draft graph version. |
| admin | GET | `/api/v1/admin/graph/versions/{version_id}` | Full camel payload of one graph version. |
| admin | POST | `/api/v1/admin/graph/versions/{version_id}/activate` | Activate a DRAFT version; the previously active one is archived. |
| admin | POST | `/api/v1/admin/graph/versions/{version_id}/duplicate` | Copy any version (typically the active one) into a new editable draft. |
| admin | PUT | `/api/v1/admin/graph/versions/{version_id}/payload` | Replace the whole payload of a DRAFT version (If-Match optimistic lock). |
| admin | GET | `/api/v1/admin/home-modules/{locale}` | Every home module row of a locale (draft+published), ordered. |
| admin | PUT | `/api/v1/admin/home-modules/{locale}` | Full-array bulk save with optimistic locking via If-Match. |
| admin | POST | `/api/v1/admin/home-modules/{locale}/validate` | Dry-run validation of a home composition payload (no writes). |
| admin | DELETE | `/api/v1/admin/learning/badges/{badge_id}` | Delete Badge |
| admin | PATCH | `/api/v1/admin/learning/badges/{badge_id}` | Update Badge |
| admin | GET | `/api/v1/admin/learning/build-status` | Build Status |
| admin | DELETE | `/api/v1/admin/learning/chapters/{chapter_id}` | Delete Chapter |
| admin | PATCH | `/api/v1/admin/learning/chapters/{chapter_id}` | Update Chapter |
| admin | GET | `/api/v1/admin/learning/courses/{course_id}/chapters` | List Chapters |
| admin | POST | `/api/v1/admin/learning/courses/{course_id}/chapters` | Create Chapter |
| admin | POST | `/api/v1/admin/learning/courses/{course_id}/chapters/reorder` | Reorder Chapters |
| admin | GET | `/api/v1/admin/learning/courses/{course_id}/glossary` | List Terms |
| admin | POST | `/api/v1/admin/learning/courses/{course_id}/glossary` | Create Term |
| admin | POST | `/api/v1/admin/learning/courses/{course_id}/import/commit` | Import Commit |
| admin | POST | `/api/v1/admin/learning/courses/{course_id}/import/preview` | Import Preview |
| admin | POST | `/api/v1/admin/learning/courses/{course_id}/link-translation` | Link Course Translation |
| admin | POST | `/api/v1/admin/learning/courses/{course_id}/sibling` | Create Course Sibling |
| admin | GET | `/api/v1/admin/learning/courses/{course_id}/translation` | Course Translation |
| admin | GET | `/api/v1/admin/learning/game/{locale}` | Get Game Settings |
| admin | PUT | `/api/v1/admin/learning/game/{locale}` | Update Game Settings |
| admin | GET | `/api/v1/admin/learning/game/{locale}/badges` | List Badges |
| admin | POST | `/api/v1/admin/learning/game/{locale}/badges` | Create Badge |
| admin | DELETE | `/api/v1/admin/learning/glossary/{term_id}` | Delete Term |
| admin | PATCH | `/api/v1/admin/learning/glossary/{term_id}` | Update Term |
| admin | GET | `/api/v1/admin/learning/lessons/{lesson_id}/learning` | Get Lesson Learning |
| admin | PUT | `/api/v1/admin/learning/lessons/{lesson_id}/learning` | Put Lesson Learning |
| admin | POST | `/api/v1/admin/learning/lessons/{lesson_id}/link-translation` | Link Lesson Translation |
| admin | POST | `/api/v1/admin/learning/lessons/{lesson_id}/publish-pair` | Publish Pair |
| admin | PATCH | `/api/v1/admin/learning/lessons/{lesson_id}/review-checks` | Update Review Checks |
| admin | POST | `/api/v1/admin/learning/lessons/{lesson_id}/sibling` | Create Lesson Sibling |
| admin | GET | `/api/v1/admin/learning/lessons/{lesson_id}/translation` | Lesson Translation |
| admin | POST | `/api/v1/admin/learning/parity` | Check Lesson Parity |
| admin | GET | `/api/v1/admin/learning/roadmaps` | List Roadmaps |
| admin | GET | `/api/v1/admin/learning/roadmaps/{slug}` | Get Roadmap |
| admin | POST | `/api/v1/admin/learning/roadmaps/{slug}/publish` | Publish Roadmap |
| admin | POST | `/api/v1/admin/learning/roadmaps/{slug}/unpublish` | Unpublish Roadmap |
| admin | GET | `/api/v1/admin/media` | List media. |
| admin | POST | `/api/v1/admin/media` | Upload media (multipart). |
| admin | GET | `/api/v1/admin/media/licenses` | Reference list of licenses ordered by name (backs the AF select box). |
| admin | GET | `/api/v1/admin/media/orphans` | List media with zero usage references. |
| admin | DELETE | `/api/v1/admin/media/{media_id}` | Delete media (blocked while referenced by content). |
| admin | GET | `/api/v1/admin/media/{media_id}` | Media detail. |
| admin | PUT | `/api/v1/admin/media/{media_id}` | Update media (optimistic locking). |
| admin | PATCH | `/api/v1/admin/media/{media_id}/presentation` | Update media presentation metadata (optimistic locking via If-Match). |
| admin | POST | `/api/v1/admin/media/{media_id}/replace` | Replace the media file (MIME-family compatible). |
| admin | GET | `/api/v1/admin/members` | List member accounts |
| admin | GET | `/api/v1/admin/members/stats` | Member counts for the admin dashboard |
| admin | GET | `/api/v1/admin/members/{member_id}` | One member account in full |
| admin | PATCH | `/api/v1/admin/members/{member_id}` | Update a member's state or staff notes |
| admin | POST | `/api/v1/admin/members/{member_id}/anonymize` | Close and anonymize a member |
| admin | POST | `/api/v1/admin/members/{member_id}/credits/adjust` | Manually credit or debit a member wallet |
| admin | POST | `/api/v1/admin/members/{member_id}/enrollments` | Enroll a member in a course by hand |
| admin | GET | `/api/v1/admin/members/{member_id}/entitlements` | List a member's entitlements |
| admin | POST | `/api/v1/admin/members/{member_id}/entitlements` | Grant an entitlement to a member |
| admin | DELETE | `/api/v1/admin/members/{member_id}/entitlements/{entitlement_id}` | Revoke a member's entitlement |
| admin | POST | `/api/v1/admin/members/{member_id}/groups` | Add a member to a cohort group |
| admin | DELETE | `/api/v1/admin/members/{member_id}/groups/{group_id}` | Remove a member from a cohort group |
| admin | GET | `/api/v1/admin/members/{member_id}/learning-detail` | Per-course completed lessons and quiz scores for one member |
| admin | POST | `/api/v1/admin/members/{member_id}/memberships` | Grant or change an area role |
| admin | DELETE | `/api/v1/admin/members/{member_id}/memberships/{area}` | Revoke an area role |
| admin | GET | `/api/v1/admin/members/{member_id}/points` | Member points, referral & rewards |
| admin | POST | `/api/v1/admin/members/{member_id}/points/adjust` | Manually adjust a member's reward points |
| admin | GET | `/api/v1/admin/members/{member_id}/progress` | The member's stored learning document |
| admin | POST | `/api/v1/admin/members/{member_id}/verification/resend` | Re-send the verification mail |
| admin | POST | `/api/v1/admin/members/{member_id}/verify` | Manually verify a member's email address |
| admin | GET | `/api/v1/admin/members/{member_id}/wallet` | Member wallet summary and recent credit ledger |
| admin | GET | `/api/v1/admin/overview/content-health` | Content health counts. |
| admin | GET | `/api/v1/admin/overview/translation-queue` | Per-slug translation queue. |
| admin | GET | `/api/v1/admin/plans` | List subscription/access plans |
| admin | POST | `/api/v1/admin/plans` | Create a plan |
| admin | DELETE | `/api/v1/admin/plans/{plan_id}` | Delete a plan |
| admin | PATCH | `/api/v1/admin/plans/{plan_id}` | Update a plan |
| admin | GET | `/api/v1/admin/promotions/codes` | List promo, invite & discount codes |
| admin | POST | `/api/v1/admin/promotions/codes` | Create one promo code |
| admin | POST | `/api/v1/admin/promotions/codes/bulk` | Bulk-generate promo or invite codes |
| admin | DELETE | `/api/v1/admin/promotions/codes/{promo_id}` | Deactivate or delete an unused promo code |
| admin | PATCH | `/api/v1/admin/promotions/codes/{promo_id}` | Update a promo code |
| admin | GET | `/api/v1/admin/promotions/codes/{promo_id}/redemptions` | Redemption history for one promo code |
| admin | GET | `/api/v1/admin/promotions/referral-config` | Get referral program config |
| admin | PUT | `/api/v1/admin/promotions/referral-config` | Update referral program config |
| admin | GET | `/api/v1/admin/promotions/referrals` | List referral events |
| admin | POST | `/api/v1/admin/promotions/referrals/{event_id}/reject` | Reject a suspicious referral event |
| admin | GET | `/api/v1/admin/publication-jobs` | List publication jobs (paged, filterable by state and locale) |
| admin | POST | `/api/v1/admin/publication-jobs/cancel-queued` | Cancel every queued publication job (optionally one locale) |
| admin | GET | `/api/v1/admin/publication-jobs/{job_id}` | Get one publication job by UUID |
| admin | POST | `/api/v1/admin/publication-jobs/{job_id}/cancel` | Cancel one queued publication job |
| admin | POST | `/api/v1/admin/publication-jobs/{job_id}/retry` | Idempotently retry a publication job with If-Match and Idempotency-Key |
| admin | GET | `/api/v1/admin/resumes` | List structured resumes. |
| admin | GET | `/api/v1/admin/resumes/{variant}/{locale}` | Fetch a structured resume document. |
| admin | PUT | `/api/v1/admin/resumes/{variant}/{locale}` | Create or update a structured resume document. |
| admin | GET | `/api/v1/admin/rewards/catalog` | List reward catalog items |
| admin | POST | `/api/v1/admin/rewards/catalog` | Create a reward catalog item |
| admin | DELETE | `/api/v1/admin/rewards/catalog/{item_id}` | Deactivate or delete a reward catalog item |
| admin | PATCH | `/api/v1/admin/rewards/catalog/{item_id}` | Update a reward catalog item |
| admin | GET | `/api/v1/admin/rewards/redemptions` | Global reward redemption history |
| admin | GET | `/api/v1/admin/rewards/rules` | List server-verified point rules |
| admin | PUT | `/api/v1/admin/rewards/rules` | Update server-verified point rules |
| admin | GET | `/api/v1/admin/site` | Get site settings. |
| admin | PUT | `/api/v1/admin/site` | Update site settings (optimistic locking). |
| admin | GET | `/api/v1/admin/site/{locale}` | Get localized site settings for admin (draft state). |
| admin | PUT | `/api/v1/admin/site/{locale}` | Update localized site settings (optimistic locking). |
| admin | POST | `/api/v1/admin/site/{locale}/publish` | Publish draft snapshot for localized site settings (PRODUCT-V2 §I04). |
| admin | GET | `/api/v1/admin/tags` | List topic tags. |
| admin | POST | `/api/v1/admin/tags` | Create a topic tag. |
| admin | DELETE | `/api/v1/admin/tags/{id}` | Delete a topic tag. |
| admin | PUT | `/api/v1/admin/tags/{id}` | Update a topic tag. |
| admin | GET | `/api/v1/admin/timeline/{locale}` | Every timeline record of a locale (draft+published), ordered; optional profile filter. |
| admin | POST | `/api/v1/admin/timeline/{locale}` | Create a timeline record (append, or insert after after_id). |
| admin | POST | `/api/v1/admin/timeline/{locale}/reorder` | Reorder the locale's records; ids must be a full permutation. |
| admin | DELETE | `/api/v1/admin/timeline/{locale}/{id}` | Delete a timeline record (hard delete; 204 no content). |
| admin | PATCH | `/api/v1/admin/timeline/{locale}/{id}` | Edit timeline record fields (optimistic locking via If-Match). |
