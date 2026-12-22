# Service misconfiguration

> Synthetic runbook, written for this project.

## Symptoms

One service is down, while other services over the very same links work. No loss_of_signal, no equipment alarm, and every physical counter is normal.

## Confirm

1. Get the path of the service and check that each link and element on it is up.
2. Check that other services on those links have no alarm.
3. Look for a recent change to this service: a wrong VLAN, a wrong endpoint or a missing step in provisioning.

## Act

1. Open a ticket on the service itself, not on a link or element.
2. Compare its configuration with the last working version, or with a working service of the same type.
3. Roll back the last change. Do not restart network elements: that would take down services that work.

## Close

Traffic flows end to end, the alarm has cleared, and the change record says what was wrong.
