"""Propose verified profile URL corrections in one review-only pull request."""

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

import steward as s

REPO = "ShieldedLabs/.github"
PROFILE = Path("profile/README.md")
REVIEWER = "aphelionz"
MARKDOWN_URL = re.compile(r"(?<=\]\()https?://[^()\s]+(?=\))")


def destination(url, repos):
    match = s.REPO.fullmatch(url)
    if match:
        old = match[1]
        if not s.NAME.fullmatch(old) or old in (".", "..") or old in {r["name"] for r in repos.values()}:
            return url
        raw = s.fetch(f"{s.API}/repos/{s.ORG}/{old}")
        if not raw:
            return url
        resolved = json.loads(raw)
        repo = repos.get(str(resolved["id"]))
        if (repo and not repo["archived"] and resolved["private"] is False
                and resolved["visibility"] == "public" and resolved["owner"]["login"] == s.ORG
                and resolved["full_name"] == f"{s.ORG}/{repo['name']}" and s.NAME.fullmatch(repo["name"])):
            return f"{s.WEB}/{repo['name']}"
    if url.startswith("http://"):
        secure = "https://" + url[7:]
        if s.SITE.fullmatch(secure) and ".." not in secure and len(secure) <= 160 and s.fetch(secure, probe=True):
            return secure
    return url


def plan(profile, repos):
    replacements = {}
    for url in sorted(set(MARKDOWN_URL.findall(profile))):
        try:
            new = destination(url, repos)
        except s.Incomplete:
            continue
        if new != url:
            replacements[url] = new
    return replacements


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def api(path, payload=None):
    command = ["gh", "api", f"repos/{REPO}/{path}"]
    if payload is None:
        return json.loads(run(*command))
    return json.loads(subprocess.check_output(
        [*command, "--method", "POST", "--input", "-"], input=json.dumps(payload), text=True))


def propose(profile, replacements):
    if not replacements:
        print("No verified URL fixes.")
        return
    digest = hashlib.sha256(json.dumps(replacements, sort_keys=True).encode()).hexdigest()[:16]
    branch = f"shielded-steward/links-{digest}"
    if api(f"pulls?state=all&head={s.ORG}:{branch}"):
        print("A pull request already covers these replacements.")
        return
    opened = api("pulls?state=open&per_page=100")
    if len(opened) == 100:
        return
    for pr in opened:
        files = api(f"pulls/{int(pr['number'])}/files?per_page=100")
        if len(files) == 100 or any(f["filename"] == str(PROFILE) for f in files):
            print("Another pull request may already cover the profile.")
            return
    if run("git", "rev-parse", "HEAD") != api("commits/main")["sha"]:
        print("The base changed. Defer until the next check.")
        return

    updated = MARKDOWN_URL.sub(lambda m: replacements.get(m[0], m[0]), profile)
    PROFILE.write_text(updated)
    run("git", "diff", "--check", "--", str(PROFILE))
    run("git", "-c", "user.name=github-actions[bot]", "-c",
        "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit", "--only", "-m", "Refresh verified organization profile links", "--", str(PROFILE))
    # Never rewrite an existing branch, even after an interrupted run.
    if run("git", "ls-remote", "--heads", "origin", f"refs/heads/{branch}"):
        run("git", "fetch", "--no-tags", "origin", f"refs/heads/{branch}")
        if run("git", "rev-parse", "FETCH_HEAD^{tree}") != run("git", "rev-parse", "HEAD^{tree}"):
            raise s.Incomplete("An existing fix branch differs. Manual review required.")
    else:
        run("git", "push", "origin", f"HEAD:refs/heads/{branch}")
    changes = "\n".join(f"- {old} → {new}" for old, new in replacements.items())
    pr = api("pulls", {"base": "main", "head": branch, "title": "Refresh organization profile links",
                       "body": "Shielded Steward verified these destinations against the public repository "
                               "inventory or the HTTPS endpoint. Please confirm the intended targets.\n\n" + changes})
    api(f"pulls/{int(pr['number'])}/requested_reviewers", {"reviewers": [REVIEWER]})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", type=Path)
    parser.add_argument("--propose", action="store_true")
    args = parser.parse_args()
    text = PROFILE.read_text()
    fixes = plan(text, json.loads(args.state.read_text())["repos"])
    if args.propose:
        propose(text, fixes)
    else:
        print(json.dumps(fixes, indent=2))
