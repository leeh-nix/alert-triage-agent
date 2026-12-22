# Network element unreachable

> Synthetic runbook, written for this project.

## Symptoms

The management system gets no answer from an element (ne_unreachable) and its KPIs stop.

## Confirm

1. If several elements went unreachable together, find the link or element nearest the core that they all depend on. That is where the fault is.
2. If only one did, check whether its services still work. If they do, only the management connection is broken.

## Act

1. Work on the fault nearer the core first. The other elements normally come back by themselves.
2. If one element stays unreachable while its links are up, connect through the console port on site.

## Close

The element answers polling again and KPIs have no new gaps for 15 minutes.
