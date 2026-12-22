# Fibre cut

> Synthetic runbook, written for this project.

## Symptoms

Critical loss_of_signal on the ports at both ends of one link, within seconds of each other. If the link was the only way to an access element, only the core-side end reports, and everything behind the link goes ne_unreachable. Services routed over the link raise service_unavailable.

## Confirm

1. Check that the link status is down and that rx_power_dbm on the reporting ports dropped to the floor in one step (about -40 dBm).
2. Check that both elements are healthy: no power_problem, normal temperature. A dead element looks similar but takes all its links down, not one.
3. Look for planned work on that route before calling it a fault.

## Act

1. Open an incident ticket on the link and list the affected services, gold priority first.
2. Ask field operations for an optical time-domain reflectometer (OTDR) test from the nearer site to find the distance to the break.
3. Send a splicing crew to that distance. They follow the optical safety runbook before touching the fibre.
4. If a spare fibre exists on the route, move the link to it while the repair is under way.

## Close

Receive power is back within 1 dB of its value before the cut, both loss_of_signal alarms have cleared, and every affected service has been up for 30 minutes.
