# Changelog

## Unreleased

- The site-build request now starts `deploy-production.yml` (`workflow_dispatch`)
  instead of sending `repository_dispatch`, so `SITE_BUILD_DISPATCH_TOKEN` needs
  only "Actions: write" on the public-site repository, not code write access.
- Lesson validator and bilingual bundle merge accept the `pylab` fence (Python a
  learner runs in the browser; the server never executes it). Widget and
  learning-copy contracts synced from the public site. No migration, no API change.
- Added member accounts, area membership and learning enrollment (`apps.membership`,
  ADR-0012): `/api/account/*` for members and `/api/v1/admin/members/*` for staff.
  A member is a non-staff `users.User` plus an `Account`; the member login marks its
  session so the staff guards refuse it. Learning progress stays one client-shaped
  document, with `Enrollment`/`LessonCompletion` projected from it.
- Migrated the tracked Django backend from the legacy monorepo into an independent repository.
- Preserved existing behavior and tests for baseline verification.
- Added standalone repository governance and migration documentation.
