# Link flapping

> Synthetic runbook, written for this project.

## Symptoms

A link that keeps going down and coming back. The loss_of_signal alarms clear by themselves, so the active alarm list may show only service_degraded warnings. Packet loss comes in spikes.

## Confirm

1. Read the alarm history of the elements at both ends of the link the affected services share. Three or more raise and clear pairs in half an hour is flapping.
2. Check that packet_loss_pct spikes at the same times and is near zero in between.

## Act

1. Open a ticket on the link, with the number of flaps and the time between them.
2. Take the link out of service in a controlled way if there is another path. A link that is steadily down does less harm than one that flaps.
3. Reseat, then replace, the optical modules at both ends, one end at a time. Clean the connectors.
4. If it still flaps, test the fibre for a loose or bent section.

## Close

No loss_of_signal on either end for 24 hours after the link is back in service.
