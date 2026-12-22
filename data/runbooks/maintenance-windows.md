# Maintenance windows

> Synthetic runbook, written for this project.

## Before planned work

Check the change calendar. Work that interrupts a service needs an approved change, notice to customers five working days ahead, and a rollback plan. The normal window is 00:00 to 05:00 local time.

## Alarms during planned work

Alarms on elements listed in an active change are expected. Acknowledge them with the change number and do not open an incident, unless they last beyond the window or appear on elements that are not listed.

## After planned work

Compare alarms and KPIs with a snapshot from before the work. Close the change only when nothing new is alarming.
