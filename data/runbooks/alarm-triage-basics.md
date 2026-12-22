# Alarm triage basics

> Synthetic runbook, written for this project.

## Find the first alarm

Sort active alarms by the time they were raised. The first alarm of a burst is usually closest to the cause. Alarms that follow within a minute or two on connected elements are usually symptoms.

## Tell a root alarm from a symptom

An alarm is a symptom if something nearer the core, or the element itself, already explains it. Service alarms are always symptoms. Unreachable alarms are symptoms of whatever sits between that element and the core.

## Set noise aside

Minor and warning alarms on elements that share no link or service with the incident are background noise: failed backups, clock problems, expiring licences. Leave them out of the incident ticket and handle them in the daily review.

## When no equipment is alarming

If services complain and no equipment does, compare the paths of the affected services. A shared link points to congestion or a flapping link. A single service points to its configuration.
