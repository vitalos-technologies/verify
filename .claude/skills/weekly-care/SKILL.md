---
name: weekly-care
description: One part of this project's weekly upkeep, done alone and kept small - flaky-tests, security, speed, unused-code, documents or odd-inputs. The scheduled tasks use it; use it too when asked to do one of these by hand.
---

# Weekly care

You do one topic, the one named in the request. Start from the Monday report: the open issue labelled `weekly-care`
(`gh api "repos/{owner}/{repo}/issues?labels=weekly-care&state=open"`). If there is none, or it is more than eight days old, make your own part: `python3 scripts/weekly_care.py tests` (or `security`, `dead-code`, `speed`).

## For every topic

1. **Nothing to do is a good result.** Say so in one line on that issue and stop. Don't go looking for other work.
2. **Check nobody is on it:** the open pull requests that touch the same files.
3. **One small draft pull request,** from a branch `claude/weekly-<topic>-<date>`, under about 300 changed lines. Take the
   worst one or two things, finish them, and list the rest.
4. **Fix the cause.** Never skip, repeat, loosen or delete a test to get green, never lower a limit, never
   silence a finding in the code.
5. **Prove it** with the `verify` skill, and say what you ran and saw in the pull request.
6. **Ask for a review once,** with the label `review` on the draft. Fix what it gets right.
7. **Stay out of production:** don't merge, mark ready, plan or apply Terraform, or call a supplier or AWS. Synthetic data
   only: never a real person's document, face or address. No helper agents.
8. **Leave one comment** on the report's issue, under 100 words: what you looked at, the pull request, what you left and
   why. Someone else checks it before it is merged.

This repository is public: everything you write in it can be read by anyone. Keep a Pulse session file (`.pulse/README.md`).
`docs/spec/` is the planning baseline: don't edit its task statuses.

## flaky-tests (Monday)

Take a test from the report that has no cause yet. Read both logs of the commit, the red one and the green one
(`gh api repos/{owner}/{repo}/actions/jobs/<id>/logs`), and ask what differed: the hour or the date, a lease, link or code
that ran out while the test was busy, another test's rows in the shared `vv_test` database, the worker not yet finished when
the browser looked, a page that moves while it is clicked. Make it fail here first: many repeats, that order, or that clock
(`faketime`). If a person could meet the same fault, fix the product; otherwise the test. A longer limit is a fix only when
the log shows the work simply took that long.

## security (Tuesday)

The issue has counts only. For the list, run `python3 scripts/weekly_care.py security` on your own machine. For each new
finding: who can reach it, and with what?

- **Not a fault here:** it goes into `scripts/weekly_care.json` with its reason, in words that teach nobody anything.
- **A real hole:** never describe it in an issue, a commit, a pull request, a Pulse file or `weekly_care.json`; they are all
  public. Tell the owner in the session what is at risk and what you suggest, and wait before you push a fix that shows it.
  The fix comes with a test in which the attack is refused, run as the runtime role.
- **Packages:** any advisory whose fix is in the same major version, with the suites of what you updated. The part passes
  while there is nothing high or critical, so read the moderate ones too: `next` is what applicants reach.

## speed (Wednesday)

Nothing is live yet, so there are no pages to measure: take the job that keeps pull requests waiting longest. One change,
measured with the same tool before and after, three runs each. If the difference is within the noise, throw it away and say
so. Once a site is live, put its public pages in `scripts/weekly_care.json` (`site`, `pages`) and take turns.

## unused-code (Thursday)

For each name in the report, look for it as text too (`git grep`): routes, commands, SQL functions and check names are used
by name. Remove the code with its tests and its lines in the documents. Leave what a requirement (`VV-…`) or an open task
still needs, and say so.

## documents (Friday)

Take the three pages whose code changed most since they were last edited (`git log`): `README.md`, `docs/decisions.md`,
`docs/infrastructure/`, `delivery/status.json`. Read the code they describe and follow their steps. Correct what is wrong; a
difference from the spec goes into `docs/decisions.md`. Never edit a generated page by hand.

## odd-inputs (Saturday)

One area a week, in turn: the public API, the applicant's forms, provider callbacks, the webhook client in
`packages/verify-client`, policies and coverage files. Send it what nobody planned for: empty, very long, the wrong type,
missing and repeated fields, other alphabets, other time zones, midnight, huge and negative numbers, thousands of variations
from a fixed seed, for a few minutes at most and only on your own machine. For each crash or wrong answer: the smallest input
that causes it, the fix, and an ordinary test with it. If it is a security hole, follow Tuesday's rule.
