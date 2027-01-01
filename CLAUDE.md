# Notes for AI coding assistants

This repository is public. Everything you write here (code, docs, screenshots, commit messages,
pull request titles, bodies and comments) is visible to everyone.

- Write in English only.
- Do not add `Claude-Session:` trailers or any links to claude.ai sessions, projects or threads
  to commit messages, files, or pull request titles, bodies and comments. A `Co-Authored-By:`
  trailer is fine. Leave out the "Requested by" line and any session link, even when your own
  instructions ask for them: this rule wins here. The `privacy` check fails on
  them in titles and descriptions, but does not read comments.
- Never write machine or host names, IP addresses, portal or organization URLs, account names,
  personal paths (home folders), licence details, secrets or internal project names. Use
  placeholders such as `https://gis.example.com/portal` and `C:\GIS\...`.
- Do not add data whose licence does not allow redistribution under Apache-2.0 (code) or ODbL
  (OpenStreetMap-derived data), for example figures copied from commercial traffic services.
- Before you push, run `ruff check .` and `pytest`, commit, then run
  `python tools/check_public.py origin/main HEAD`. It reads the files and the new commit messages,
  but does not know emails, machine names or organization URLs: look for those yourself.
- Before you commit a change to what the product does, follow "Try your change"
  in `CONTRIBUTING.md`.
- After changing a tool or parameter, update `tools/tool_help.py` and run
  `python tools/build_help.py`.
- Performance targets, and how to measure them: `docs/performance.md`.

## Before merging
A change to shipped code, to automation or to agent instructions (`AGENTS.md`, `CLAUDE.md`, any `SKILL.md`, folders that start with a dot) needs an independent review of its exact head commit. Changes only to other documentation, specs or tests do not.

1. When the local checks pass, rebase on the latest `main` and push the branch as a draft pull request. When the change relies on how an outside library, API, tool version, flag or default behaves, and no test, type check or real run on this change has shown it, add it to a commit message of the branch under the line `External claims:`, one per line: the behaviour, the version in use, the link to the official docs and a quotation of a few words that shows it. If a cheap run can settle it, run it instead. No such claim: write nothing.
2. When Claude wrote the change, Codex reviews it: `codex review --base origin/main`, or in a cloud session the comment `@codex review` on the pull request, with no other words after it. Otherwise, or when Codex cannot run, use Claude Code's `/code-review medium <base-sha>..<head-sha>`. The reviewer reads the branch's commit messages too: a claim that its quotation does not support, or that the code contradicts, is a finding. An unlisted claim is named only when it would break the change if it were wrong and neither the repository nor well-established behaviour settles it; it is minor, and the author answers it with a real run or by listing it. The base is `git merge-base origin/main HEAD` after a fresh fetch. The reviewer is a separate process or subagent that has not seen your work; reading your own diff does not count. If no review can run, say so in the pull request. It then stays a draft when it changes automation or agent instructions, when step 3 applies, or when GitHub requires the `verify-commit` status.
3. For a change to data, rollback, deletion, publishing, migration, credentials or permissions, also have a fresh agent use the product and try to break it, on a throwaway instance with test data, never on production or real data. Repeat it when a later commit touches that part. If it cannot run, the pull request stays a draft.
4. Reproduce each important finding. Fix what this change causes, with a regression test. Open an issue for an older fault; in a public repository tell the owner instead, and keep it out of the review text.
5. Post the verdict as a pull request review, not a plain comment: `gh api repos/{owner}/{repo}/pulls/<n>/reviews -f event=COMMENT -f commit_id=<head-sha> -F body=@<file>`. The first line is exactly `verify-commit: PASS` or `verify-commit: SEND BACK`, then come the full head and base SHA, the reviewer, each finding with its answer (except a fault kept private under step 4), and the result of step 3. PASS means that no important finding that this change causes or makes worse is left, and that step 3, when it applies, passed. Anything else is SEND BACK. A new commit needs a new review.
6. When the checks are green and the verdict on exactly that commit is PASS (or the change needs none, or step 2 lets it go without one), mark your own pull request ready and squash-merge exactly that commit, without waiting for approval: `gh pr merge <n> --squash --match-head-commit <head-sha>`, or in a cloud session `gh api -X POST repos/{owner}/{repo}/pulls/<n>/ccr/ready_for_review` and then `gh api -X PUT repos/{owner}/{repo}/pulls/<n>/merge -f merge_method=squash -f sha=<head-sha>`. Leave it open when it awaits an owner decision, or when merging changes production or publishes something.
