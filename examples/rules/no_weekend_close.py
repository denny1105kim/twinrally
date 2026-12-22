"""A custom rule: nobody closes an item on a weekend.

Twinrally starts this program for every verb listed in `on`, gives it one JSON object on standard input, and reads the exit code:
0 = fine, 2 = refused (the text on standard output is the reason). Anything else counts as a broken rule and refuses as well.

[[rules.custom]]
name = "no-weekend-close"
on = ["close"]
command = ["python3", "rules/no_weekend_close.py"]
"""

import datetime as dt
import json
import sys

event = json.load(sys.stdin)
now = dt.datetime.fromisoformat(event["now"]) if "now" in event else dt.datetime.now()
if now.weekday() >= 5:
    print("Nobody is here to notice if it breaks. Close it on Monday")
    sys.exit(2)
