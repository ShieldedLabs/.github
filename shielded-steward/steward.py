"""Run the public Shielded Steward checks. Standard library only, Python 3.11+."""

import argparse
import hashlib
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

ORG = "ShieldedLabs"
API = "https://api.github.com"
WEB = f"https://github.com/{ORG}"
ROOT = Path(__file__).resolve().parent
ZONE = ZoneInfo("America/Sao_Paulo")
NAME = re.compile(r"[a-zA-Z0-9._-]{1,100}")
SITE = re.compile(r"https://(?:(?:www|nsm)\.)?shieldedlabs\.net(?:/[a-zA-Z0-9._/-]*)?(?=[)\"'<>\s]|$)")
REPO = re.compile(r"https://github\.com/ShieldedLabs/([A-Za-z0-9_.-]+)/?(?=[)\"'<>\s]|$)", re.I)
HOSTS = {"shieldedlabs.net", "www.shieldedlabs.net", "nsm.shieldedlabs.net"}


class Incomplete(Exception):
    """An incomplete observation must not replace the last good snapshot."""


def allowed(url):
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.netloc in HOSTS | {"api.github.com", "raw.githubusercontent.com"}


class Redirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl):
            raise Incomplete("Redirect outside the public source list")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, *, probe=False):
    """Never attach a token. Only 404/410 are negative results."""
    if not allowed(url):
        raise Incomplete("Source outside the public source list")
    for attempt in range(2):
        try:
            request = Request(url, headers={"User-Agent": "Shielded-Steward/1.0"})
            with build_opener(Redirects()).open(request, timeout=12) as response:
                if response.status != 200:
                    raise Incomplete("Unexpected response")
                if probe:
                    return True
                data = response.read(4_000_001)
                if len(data) > 4_000_000:
                    raise Incomplete("Unexpected response size")
                return data.decode("utf-8", errors="replace")
        except HTTPError as exc:
            if exc.code in (404, 410):
                return None
            if exc.code < 500:
                break
        except (URLError, TimeoutError):
            pass
        if not attempt:
            time.sleep(2)
    raise Incomplete("Public source unavailable or rate limited")


def pages(endpoint):
    for page in range(1, 101):
        raw = fetch(f"{API}/{endpoint}&per_page=100&page={page}")
        rows = json.loads(raw or "null")
        if not isinstance(rows, list):
            raise Incomplete("Expected a complete GitHub list")
        yield from rows
        if len(rows) < 100:
            return
    raise Incomplete("Pagination did not finish")


def inventory():
    repos = {}
    for r in pages(f"orgs/{ORG}/repos?type=public&sort=full_name&direction=asc"):
        name, key = r["name"], str(r["id"])
        if (r["private"] is not False or r["visibility"] != "public"
                or r["owner"]["login"] != ORG or r["full_name"] != f"{ORG}/{name}"
                or not NAME.fullmatch(name) or name in (".", "..")
                or not key.isdecimal() or key in repos):
            raise Incomplete("Unexpected visibility, owner, name or duplicate ID")
        repos[key] = {"name": name, "fork": r["fork"], "archived": r["archived"],
                      "issues": r["has_issues"], "homepage": r.get("homepage") or ""}
    count = json.loads(fetch(f"{API}/orgs/{ORG}"))["public_repos"]
    names = {r["name"].lower() for r in repos.values()}
    if len(names) != count or len(repos) != count or ".github" not in names:
        raise Incomplete("Public repository count mismatch")
    return repos


def link(name):
    return f"[{name}]({WEB}/{name})"


def check(repos, today, profile):
    """Publish only fixed templates, validated names, dates and public references."""
    checks, unknown, hits = {}, set(), {}
    docs, boards = 0, 0
    by_name = {r["name"].lower(): r for r in repos.values()}
    for key, repo in repos.items():
        name = repo["name"]
        if repo["archived"]:
            continue
        if name == ".github":
            doc = profile
        else:
            doc = fetch(f"https://raw.githubusercontent.com/{ORG}/{name}/HEAD/README.md")
            if doc is not None:
                docs += 1
        for url in SITE.findall((doc or "") + "\n" + repo["homepage"]):
            if len(url) <= 160 and ".." not in url and "//" not in url[8:]:
                if not urlsplit(url).path:
                    url += "/"
                checks.setdefault(url, set()).add(name)

        # Only the curated profile makes a claim about which repositories are current.
        if name == ".github":
            for target in REPO.findall(doc):
                if not NAME.fullmatch(target) or target in (".", ".."):
                    continue
                dest = by_name.get(target.lower())
                if dest and dest["archived"]:
                    hits["archive:" + target.lower()] = (1, f"Check the profile link to the archived repository {link(dest['name'])}.")
                elif not dest:
                    hits["missing:" + target.lower()] = (1, f"Verify the profile link to {link(target)}. It is absent from the public inventory.")

        if repo["issues"] and not repo["fork"]:
            boards += 1
            for m in pages(f"repos/{ORG}/{name}/milestones?state=open"):
                if not m["due_on"] or not m["open_issues"]:
                    continue
                due = date.fromisoformat(m["due_on"][:10])
                if today - due >= timedelta(days=7):
                    number = int(m["number"])
                    ref = f"[{name} milestone {number}]({WEB}/{name}/milestone/{number})"
                    hits[f"due:{key}:{number}:{due}"] = (3, f"{ref} has open work past {due}. Confirm the due date with the maintainer.")

    if not checks or len(checks) > 80:
        raise Incomplete("Unexpected number of official site links")
    for url, names in sorted(checks.items()):
        fingerprint = "site:" + hashlib.sha256(url.encode()).hexdigest()
        try:
            found = fetch(url, probe=True)
        except Incomplete:
            unknown.add(fingerprint)
            continue
        if not found:
            source = ".github" if ".github" in names else sorted(names)[0]
            hits[fingerprint] = (1 if source == ".github" else 2,
                                 f"Verify [this link]({url}) in {link(source)}. The site returned 404 or 410 on two weekly checks.")
    stats = (docs, boards, len(checks), len(unknown))
    return hits, unknown, stats


def cutoff(day):
    """Most recent Tuesday at midnight in the reporting timezone."""
    return day - timedelta(days=(day.weekday() - 1) % 7)


def activity(today, repos):
    end = cutoff(today)
    first = end - timedelta(days=7)
    lower = datetime.combine(first, datetime.min.time(), ZONE).astimezone(timezone.utc)
    upper = datetime.combine(end, datetime.min.time(), ZONE).astimezone(timezone.utc)
    span = lower.strftime("%Y-%m-%dT%H:%M:%SZ") + ".." + (upper - timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    names = {r["name"] for r in repos.values()}
    rows, totals = {}, []
    metrics = [("pr", "created"), ("pr", "merged"), ("issue", "created"), ("issue", "closed")]
    for column, (kind, event) in enumerate(metrics):
        query = urlencode({"q": f"org:{ORG} is:public is:{kind} {event}:{span}"})
        search = "pullrequests" if kind == "pr" else "issues"
        seen = set()
        for page in range(1, 11):
            data = json.loads(fetch(f"{API}/search/issues?{query}&per_page=100&page={page}"))
            if data["incomplete_results"] or data["total_count"] > 1000:
                raise Incomplete("Incomplete weekly activity search")
            for item in data["items"]:
                repo = item["repository_url"].removeprefix(f"{API}/repos/{ORG}/")
                number = int(item["number"])
                if repo not in names or (repo, number) in seen:
                    raise Incomplete("Unverified repository or duplicate search result")
                seen.add((repo, number))
                rows.setdefault(repo, [0] * 4)[column] += 1
            if len(seen) == data["total_count"]:
                break
            if len(data["items"]) < 100 or page == 10:
                raise Incomplete("Incomplete activity pagination")
        totals.append(f"[{len(seen)}](https://github.com/search?{query}&type={search})")
    lines = [f"## Public activity · {first} to {end - timedelta(days=1)}", "",
             "Seven complete days in São Paulo. Each total links to its GitHub search.", "",
             "| Repository | PRs opened | PRs merged | Issues opened | Issues closed |",
             "| --- | ---: | ---: | ---: | ---: |"]
    for repo in sorted(rows, key=str.lower):
        lines.append(f"| {link(repo)} | " + " | ".join(map(str, rows[repo])) + " |")
    return lines + ["| **Total** | " + " | ".join(totals) + " |", ""]


def select(previous, hits, unknown):
    """Keep pending checks and suppress repeats until recovery or a material change."""
    seen = previous.get("signals", {})
    signals = {k: seen[k] for k in unknown if k in seen}
    selected = []
    for key, (rank, message) in sorted(hits.items(), key=lambda pair: (pair[1][0], pair[0])):
        if seen.get(key) == "reported":
            signals[key] = "reported"
        elif key.startswith("site:") and key not in seen:
            signals[key] = "pending"
        elif len(selected) < 3:
            selected.append(message)
            signals[key] = "reported"
        else:
            signals[key] = "pending"
    return selected, signals


def render(today, repos, previous, hits, unknown, stats, weekly):
    # Transient source data never belongs in the archive.
    repos = {k: {field: r[field] for field in ("name", "fork", "archived", "issues")}
             for k, r in repos.items()}
    docs, boards, urls, unavailable = stats
    selected, signals = select(previous, hits, unknown)
    rows = sorted(repos.values(), key=lambda r: r["name"].lower())
    active = [r for r in rows if not r["archived"]]
    forks = sum(r["fork"] for r in active)
    lines = [f"# Shielded Steward · {today}", "",
             f"**{len(rows)} public repositories** · {len(active)-forks} originals · "
             f"{forks} forks · {len(rows)-len(active)} archived", "",
             "## Follow-up", ""]
    lines.extend([f"- {s}" for s in selected] or ["No new items met the reporting criteria."])
    old = previous.get("repos", {})
    if old:
        added = len(repos.keys() - old.keys())
        left = len(old.keys() - repos.keys())
        changed = [link(r["name"]) for k, r in repos.items() if k in old and old[k] != r]
        lines.extend(["", f"Since {previous['date']}, {added} joined and {left} left the public inventory."])
        if changed:
            lines.append("Name, fork, archive or issue setting changed for " + ", ".join(changed) + ".")
    lines.extend(["", *weekly, "## Coverage", "",
                  f"Checked the [organization profile]({WEB}/.github/blob/main/profile/README.md), "
                  f"{docs} root README.md files and open milestones in {boards} repositories.",
                  f"Official site links tested: {urls}. Inconclusive responses: {unavailable}.",
                  "", "<details>", "<summary>Public inventory</summary>", "",
                  "| Repository | Type | Status |", "| --- | --- | --- |"])
    for r in rows:
        kind = "Fork" if r["fork"] else "Original"
        status = "Archived" if r["archived"] else "Open"
        lines.append(f"| {link(r['name'])} | {kind} | {status} |")
    lines.extend(["", "</details>", "", f"[Scope and review criteria]({WEB}/.github/tree/main/shielded-steward)", ""])
    return "\n".join(lines), {"date": str(today), "repos": repos, "signals": signals}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    today = datetime.now(ZONE).date()
    previous = json.loads(args.previous.read_text()) if args.previous else {}
    if previous:
        last = date.fromisoformat(previous["date"])
        if last > today:
            raise Incomplete("Future baseline")
        if cutoff(last) == cutoff(today):
            print("A snapshot already exists for this week.")
            return
    repos = inventory()
    profile = (ROOT.parent / "profile/README.md").read_text()
    result = check(repos, today, profile)
    report, state = render(today, repos, previous, *result, activity(today, repos))
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / f"{today}.md").write_text(report)
    (args.output / "state.json").write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    print(f"{today} · {len(repos)} public repositories · {len(result[1])} inconclusive site checks")


if __name__ == "__main__":
    main()
