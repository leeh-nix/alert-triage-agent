# Link congestion

> Synthetic runbook, written for this project.

## Symptoms

Quality-of-service warnings (service_degraded) on several services at once, with no equipment alarm anywhere. Customers report slowness, not outages.

## Confirm

1. Find the link that all the affected services share.
2. Check utilization_pct on it: over 90 for more than ten minutes, with latency_ms and packet_loss_pct rising at the same time, is congestion.
3. Check the time of day and recent changes. Traffic moved from another link during a repair is a common cause.

## Act

1. Open a ticket on the link and note peak utilization and affected services.
2. Move bronze services, then silver, to another path until utilization is under 70.
3. Check that gold services are in the priority queue.
4. If it happens every day at the same hour, ask capacity planning for an upgrade.

## Close

Utilization is under 80 at the next daily peak and the warnings have cleared.
