"""How StepSolve is being used, in the terminal.

    make stats          # the live site, from the files on S3 (your AWS login)
    make stats-demo     # the same report over made-up data

The files are copied to .analytics/ (days already there are skipped) and totalled on your
computer, so nothing runs on the server. Days are UTC, and today isn't in yet.
"""

from __future__ import annotations

import argparse
import os
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from stepsolve_analytics.demo import write_days
from stepsolve_analytics.files import S3Archive, key
from stepsolve_analytics.rollup import Stats, open_days, totals

LOCAL = Path(".analytics")
WAYS = ("typed", "example", "recent", "link", "picture", "phone", "voice")


def words(label: str) -> str:
    return "suggested by AI" if label == "ai" else label.replace("_", " ")


def share(part: float, whole: float) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "-"


def seconds(ms: float | None) -> str:
    return "-" if ms is None else f"{ms / 1000:.2f} s"


def labelled(stats: Stats, metric: str) -> list[tuple[str, float]]:
    """A metric's labels, largest first."""
    found = [(label, value) for (name, label), value in stats.items() if name == metric]
    return sorted(found, key=lambda pair: (-pair[1], pair[0]))


def render(stats: Stats, per_day: list[tuple[date, int, int]], days: int) -> str:
    def n(metric: str, label: str = "") -> float:
        return stats.get((metric, label), 0)

    first, last = per_day[0][0], per_day[-1][0]
    lines = [
        f"StepSolve, {first} to {last} (UTC): {n('visits'):.0f} visits,"
        f" {n('asks'):.0f} problems asked",
        "",
        "Each day            visits  problems",
    ]
    top = max((asks for _, _, asks in per_day), default=0) or 1
    for day, visits, asks in per_day:
        lines.append(f"  {day}  {visits:10}{asks:10}  {'#' * round(24 * asks / top)}")
    if len(per_day) < days:
        lines.append(f"  ({len(per_day)} of the last {days} days have any events)")

    lines += ["", "Kinds of problem"]
    lines += [
        f"  {words(kind):24}{count:6.0f}{share(count, n('asks')):>7}"
        for kind, count in labelled(stats, "ask_kind")
    ]
    lines += ["", "How they were entered     asked  read ok  solved unedited"]
    for way in WAYS:
        asked, read = n("ask_input", way), n("read", way)
        if not asked and not read:
            continue
        line = f"  {way:22}{asked:7.0f}"
        if way in ("picture", "phone", "voice"):
            kept = share(asked - n("ask_edited", way), asked)
            line += f"{share(n('read_ok', way), read):>9}{kept:>17}"
        lines.append(line)

    lines += ["", "Methods                   shown   used  finished"]
    for method, shown in labelled(stats, "method_shown")[:12]:
        finished = share(n("method_finished", method), n("method_stepped", method))
        used = n("method_used", method)
        lines.append(f"  {words(method):22}{shown:7.0f}{used:7.0f}{finished:>10}")
    lines.append("  (used: went past step 1, or showed all; finished: of those going step by step)")

    checked = n("ai_passed") + n("ai_rejected")
    lines += [
        "",
        f"AI methods that passed the check: {n('ai_passed'):.0f} of {checked:.0f}"
        f" ({share(n('ai_passed'), checked)})",
        "",
        "Time to an answer         typical   slowest 5%",
    ]
    for label, title in (("cached", "seen before"), ("new", "new problem")):
        p50, p95 = stats.get(("answer_ms_p50", label)), stats.get(("answer_ms_p95", label))
        lines.append(f"  {title:22}{seconds(p50):>9}{seconds(p95):>13}")
    failed = n("asks") - n("ask_outcome", "ok")
    lines += [
        "",
        f"Problems that got no answer: {failed:.0f} ({share(failed, n('asks'))})",
        f"Server: {n('solves'):.0f} solve requests, {share(n('solves_cached'), n('solves'))} from"
        f" the cache; {n('jobs_failed'):.0f} of {n('jobs'):.0f} solver jobs failed",
    ]
    return "\n".join(lines)


def report(folder: Path, last: date, days: int) -> str:
    wanted = [last - timedelta(days=n) for n in reversed(range(days))]
    files = [folder / key(day) for day in wanted if (folder / key(day)).exists()]
    if not files:
        return f"No statistics yet for {wanted[0]} to {last} (UTC). A day is added the night after."
    with open_days(files) as con:
        per_day = con.execute(
            'SELECT CAST("at" AS DATE), count(DISTINCT visit),'
            " count(*) FILTER (WHERE name = 'ask') FROM events GROUP BY 1 ORDER BY 1"
        ).fetchall()
        if not per_day:
            return "The files for those days have no events in them."
        return render(totals(con), per_day, days)


def main() -> None:
    ap = argparse.ArgumentParser(description="Print StepSolve's usage statistics.")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--demo", action="store_true", help="made-up data")
    ap.add_argument("--dir", type=Path, help="read files from this folder instead of S3")
    args = ap.parse_args()
    today = datetime.now(UTC).date()
    yesterday = today - timedelta(days=1)
    if args.demo:
        with tempfile.TemporaryDirectory() as tmp:
            write_days(Path(tmp), yesterday, args.days)
            print("MADE-UP DATA\n\n" + report(Path(tmp), yesterday, args.days))
        return
    if args.dir:  # a local run may have archived today
        print(report(args.dir, today, args.days))
        return
    import boto3  # noqa: PLC0415 - only here

    region = os.environ.get("AWS_DEFAULT_REGION", "us-east-2")
    account = boto3.client("sts", region_name=region).get_caller_identity()["Account"]
    bucket = os.environ.get("OPS_BUCKET", f"stepsolve-ops-{account}")
    s3 = S3Archive(boto3.client("s3", region_name=region), bucket)
    s3.fetch(LOCAL, yesterday - timedelta(days=args.days - 1))
    print(report(LOCAL, yesterday, args.days))


if __name__ == "__main__":
    main()
