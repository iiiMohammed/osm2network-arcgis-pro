# Notes for AI coding assistants

This repository is public. Everything you write here (code, docs, screenshots, commit messages,
pull request titles, bodies and comments) is visible to everyone.

- Write in English only.
- Do not add `Claude-Session:` trailers or any links to claude.ai sessions, projects or threads
  to commit messages or files. A `Co-Authored-By:` trailer is fine. In pull request bodies, the
  owner's "Requested by" attribution line with its project link is allowed; add no other links.
- Never write machine or host names, IP addresses, portal or organization URLs, account names,
  personal paths (home folders), licence details, secrets or internal project names. Use
  placeholders such as `https://gis.example.com/portal` and `C:\GIS\...`.
- Do not add data whose licence does not allow redistribution under Apache-2.0 (code) or ODbL
  (OpenStreetMap-derived data), for example figures copied from commercial traffic services.
- Before you push, run `ruff check .`, `pytest` and `python tools/check_public.py`.
- Before you commit a change to what the product does, follow "Try your change"
  in `CONTRIBUTING.md`.
- After changing a tool or parameter, update `tools/tool_help.py` and run
  `python tools/build_help.py`.
- Performance targets, and how to measure them: `docs/performance.md`.

## Before merging
A change to shipped code needs an independent review of its exact head commit. Changes only to documentation, specs, comments or tests do not.

1. When the local checks pass, rebase on the latest `main` and push the branch as a draft pull request.
2. Run Claude Code's `/code-review medium <base-sha>..<head-sha>`, or `codex review --base origin/main` in another agent. The base is `git merge-base origin/main HEAD` after a fresh fetch. The reviewer is a separate process or subagent that has not seen your work; reading your own diff does not count. If no review can run, say so in the pull request; a change to data, permissions, publishing or rollback then stays a draft.
3. Reproduce each important finding. Fix what this change causes, with a regression test. Open an issue for an older fault.
4. Post one comment: `verify-commit: PASS`, the full head and base SHA, the reviewer, and each finding with its answer. A new commit needs a new review.
5. When the checks are green, mark your own pull request ready and squash-merge exactly that commit, without waiting for approval. Leave it open when it awaits an owner decision, or when merging changes production or publishes something.
