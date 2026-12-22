"""When to email: once in the evening when NSE's new file is out, and again at 7 am on weekdays.

GitHub starts scheduled runs hours late, so nothing here depends on which schedule entry fired,
only on the clock when the run really starts. A run that starts in the night waits for 7 am.

`python scanner/timing.py` is the workflow's first job: it waits if needed and tells the scan to go or not.
"""
import json
import os
import time
import urllib.request
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
# Minutes after midnight IST. GitHub stops a job after 6 hours, so a wait can't start before 1:15 am.
WAIT_FROM, WAIT_TO = 75, 6 * 60 + 58
MORNING, OPEN = 6 * 60 + 55, 9 * 60 + 15


def minutes(now):
    return now.hour * 60 + now.minute


def wait_seconds(now):
    """How long a run starting at `now` should wait for the 7 am email (0 = don't wait)."""
    if now.weekday() > 4 or not WAIT_FROM <= minutes(now) < WAIT_TO:
        return 0
    return (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(minutes=WAIT_TO) - now).total_seconds()


def email_slot(now, asof, state, force=False):
    """'morning', 'evening', 'forced' or None. state: emailed = last trading day sent, morning = last 7 am email's date."""
    if now.weekday() < 5 and MORNING <= minutes(now) < OPEN and state.get("morning", "") < now.date().isoformat():
        return "morning"
    if asof > state.get("emailed", ""):
        return "evening"
    return "forced" if force else None


def mark_sent(state, slot, now, asof):
    """The state to save after an email went out."""
    s = dict(state)
    if asof > s.get("emailed", ""):
        s["before"], s["emailed"] = s.get("emailed", ""), asof
    if slot == "morning":
        s["morning"] = now.date().isoformat()
    return s


def news_since(state, asof):
    """Trades closed after this day are news. The 7 am email repeats the evening email's news."""
    return state.get("before", "") if asof == state.get("emailed") and "before" in state else state.get("emailed", "")


def other_run_waiting():
    """True if an earlier scheduled run is still going, so this one needn't wait as well."""
    try:
        me = int(os.environ["GITHUB_RUN_ID"])
        req = urllib.request.Request(
            f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/actions/workflows/daily.yml/runs"
            "?event=schedule&status=in_progress&per_page=50",
            headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return any(x["id"] < me for x in json.load(r)["workflow_runs"])
    except Exception as e:  # if unsure, wait too: the 7 am email is still sent only once
        print(f"Could not check for other runs: {type(e).__name__}: {e}")
        return False


def main():
    go, now = True, datetime.now(IST)
    print(f"Started at {now:%a %d %b %H:%M} IST")
    if os.environ.get("GITHUB_EVENT_NAME") == "schedule":
        secs = wait_seconds(now)
        if secs and other_run_waiting():
            print("Another run is already waiting for 7 am. Nothing to do.")
            go = False
        elif secs:
            print(f"Waiting {secs / 60:.0f} minutes for the 7 am email", flush=True)
            time.sleep(secs)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write(f"go={'true' if go else 'false'}\n")


if __name__ == "__main__":
    main()
