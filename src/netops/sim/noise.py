"""Background noise: alarms that have nothing to do with the fault (docs/PLAN.md §6).

A real alarm list is never clean. Noise tests whether the agent can tell an
unrelated minor alarm from a symptom, so three rules keep it fair:

* only on elements the fault did not touch, so topology can rule it out;
* only minor or warning, and never a cause that a fault also raises;
* only about things we keep no KPI for. A "CPU high" alarm next to a normal CPU
  series would be a contradiction, and the agent would be right to dig into it.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from typing import Literal

from netops.sim.faults import AlarmEvent, FaultEffect
from netops.sim.topology import Topology

NoiseLevel = Literal["none", "light", "heavy"]
NOISE_COUNTS: dict[str, tuple[int, int]] = {"none": (0, 0), "light": (2, 4), "heavy": (15, 30)}
CLEARED_SHARE = 0.4

# (probable_cause, event_type, severity, description)
NOISE_ALARMS = (
    ("config_backup_failed", "processing", "warning", "Nightly configuration backup failed on {ne}"),
    ("time_sync_lost", "processing", "minor", "{ne} lost its time server"),
    ("login_failures", "processing", "warning", "Repeated failed logins on {ne}"),
    ("license_expiring", "processing", "warning", "Feature licence on {ne} expires in 14 days"),
    ("inventory_mismatch", "equipment", "warning", "Installed module on {ne} differs from inventory"),
    ("battery_test_overdue", "environmental", "warning", "Backup battery test overdue at {site}"),
    ("cabinet_door_open", "environmental", "minor", "Cabinet door open at {site}"),
)


def background_alarms(topo: Topology, effect: FaultEffect, level: NoiseLevel,
                      window_start: datetime, rng: random.Random) -> list[AlarmEvent]:
    """Noise alarms spread over the whole scenario, some already cleared."""
    touched = {a.ne_id for a in effect.alarms} | effect.silent_nes
    quiet = [e for ne_id, e in sorted(topo.elements.items()) if ne_id not in touched]
    seconds = int((effect.end - window_start).total_seconds())
    alarms = []
    for _ in range(rng.randint(*NOISE_COUNTS[level])):
        element = rng.choice(quiet)
        cause, event_type, severity, text = rng.choice(NOISE_ALARMS)
        raised = rng.randrange(seconds - 60)
        cleared = rng.randint(raised + 30, seconds) if rng.random() < CLEARED_SHARE else None
        alarms.append(AlarmEvent(
            element.ne_id, None, window_start + timedelta(seconds=raised), severity, event_type, cause,
            text.format(ne=element.ne_id, site=element.site), "noise",
            None if cleared is None else window_start + timedelta(seconds=cleared)))
    return alarms
