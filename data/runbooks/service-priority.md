# Service priority and customer updates

> Synthetic runbook, written for this project.

## Order of restoration

Restore gold services first, then silver, then bronze. Within a level, restore mobile backhaul first, because one link carries many users.

## Customer updates

Tell gold customers within 15 minutes of an outage and every hour after that. Say what is affected and when the next update comes. Do not guess at a repair time.
