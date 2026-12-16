# Shielded Steward

Shielded Steward is an autonomous agent that monitors Shielded Labs’ public GitHub repositories weekly, flags outdated information, and proposes fixes for human review.

Every Tuesday at 12:00 UTC, it gives maintainers one dated report with up to three new items worth checking. It groups verified URL corrections into a single pull request.

[Read the December 8–14 sample](reports/2026-12-15.md) · [View the workflow](../.github/workflows/shielded-steward.yml) · [Read the editorial instructions](agent.md)

## Where to find the reports

The first snapshot is included here for review. After the first successful workflow run, choose the `shielded-steward-reports` branch and open `shielded-steward/reports/`. Each `YYYY-MM-DD.md` contains the public inventory and follow-up items. The adjacent `state.json` tracks repository IDs, names, status flags and pending or previously reported checks. An unchanged finding stays out of subsequent summaries.

The activity table covers seven complete days, from Tuesday at 00:00 UTC through the end of Monday UTC. It counts pull requests opened and merged and issues opened and closed. These are separate counts. The filename uses the scheduled Tuesday's date. The coverage section gives the actual UTC collection date, including for late runs. The linked GitHub searches may change as repositories or issues change.

The archive has its own history. A second run in the same reporting week leaves it unchanged. If a Tuesday run fails, use **Actions → Shielded Steward → Run workflow** on `main` before the next Tuesday. No weekly pull request is needed to publish the report.

## What qualifies for review

| Source | When to flag it |
| --- | --- |
| Organization profile | A linked Shielded Labs repository is archived or absent from the public list. Verify the destination before editing. |
| Official site links | A link returns 404 or 410 in two weekly observations. Timeouts, rate limits and access errors are inconclusive. |
| Open milestones | A non-fork repository has a milestone at least seven days past its due date with work still open. |

The collector compares the public repository count with the paginated inventory. It checks the profile, available root `README.md` files on default branches and repository homepages for plain HTTPS links to `shieldedlabs.net`, `www.shieldedlabs.net` and `nsm.shieldedlabs.net`. It skips archived repositories as sources. A clean report covers only these checks. It makes no judgment about project activity, technical correctness or release readiness.

## How it runs

The [scheduled workflow](../.github/workflows/shielded-steward.yml) runs on GitHub-hosted Linux runners. Collection uses public HTTP endpoints without credentials. It excludes private and internal repositories, rejects inconsistent inventories and never runs code from the repositories it checks. A failed collection leaves the previous archive intact.

The publishing job uses `contents: write` to append reports to the archive branch with a regular Git push. The repository must allow Actions and permit that push. The run fails on incomplete inventory or activity searches. If a report is missing, review the Actions log.

### Automatic fixes and human review

[The fix job](fixes.py) only edits Markdown link destinations in `profile/README.md`. It can follow a GitHub repository rename when the old URL resolves to the same public Shielded Labs repository ID in the current inventory. It can also upgrade an HTTP link to a verified HTTPS endpoint on the same approved site. It leaves descriptions, project selections, contact details, pins and other repositories untouched.

The job groups verified fixes into one branch and requests review from [Mark Henderson](https://github.com/aphelionz) alone. It skips an existing proposal for the same replacements and defers when another PR touches the profile. Maintainers approve and merge. The workflow never approves, merges or writes to `main`.

This job needs `contents: write`, `pull-requests: write` and repository policy allowing GitHub Actions to create pull requests. It uses the repository token. If policy blocks a proposal, check that job separately. Weekly reports can still publish. The preview command below makes no changes.

### Optional Codex review

The weekly collector works without a model or an API key. To enable the separate [Codex action](https://developers.openai.com/codex/github-action/), a maintainer can configure the repository secret `SHIELDED_STEWARD_OPENAI_API_KEY` and set the Actions variable `SHIELDED_STEWARD_CODEX` to `true`. This sends public review context to OpenAI and incurs API usage. Enable it only after approving that use.

The read-only job uses the [agent instructions](agent.md) to suggest wording and review the evidence. Its output is visible in the public workflow log. It has no write permission and cannot change the archived report or trigger fixes.

## Run locally

From the repository root, use Python 3.11 or later. The tests are offline. Collection contacts public endpoints and writes only to the specified directory.

```sh
python3 -B -m unittest discover -s shielded-steward
python3 -B shielded-steward/steward.py --output /tmp/steward-preview
python3 -B shielded-steward/fixes.py /tmp/steward-preview/state.json
```

For a comparison, pass `--previous` with the prior week's public `state.json`. Keep the output directory separate from the reviewed baseline.
