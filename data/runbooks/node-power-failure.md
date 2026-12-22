# Node power failure

> Synthetic runbook, written for this project.

## Symptoms

One power_problem alarm (a dying gasp) from an element, followed by loss_of_signal on every neighbour's port that faces it. The element and anything only reachable through it go ne_unreachable. The element stops sending KPIs.

## Confirm

1. Check that all links of the element are down, not just one.
2. Check that its last KPI sample is from just before the alarm.
3. Ask the site contact whether the whole site lost power or only this rack.

## Act

1. Open an incident ticket on the element and list the services through it.
2. If the site lost mains, contact the power supplier and check how long the batteries at neighbouring elements will last.
3. If only this element is dark, send an engineer with a spare power supply unit. Check breakers and feeds A and B before replacing anything.
4. Do not power-cycle neighbours: their alarms are symptoms.

## Close

The element answers management polling, its links are up, KPIs are arriving again, and power feeds A and B both read normal.
