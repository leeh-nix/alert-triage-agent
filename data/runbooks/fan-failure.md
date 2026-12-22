# Fan failure and overheating

> Synthetic runbook, written for this project.

## Symptoms

A high_temperature alarm on one element, with temperature_c climbing steadily. Later, card resets on the same element and loss_of_signal alarms on its neighbours that clear by themselves within a minute or two.

## Confirm

1. Plot temperature_c for the last two hours. A steady climb on one element is a cooling fault in that element.
2. Compare with other elements at the same site. If all of them are warming up, the room's air conditioning is the problem.

## Act

1. Open a ticket on the element. Above 85 C treat it as urgent: it may shut itself down.
2. Send an engineer with a spare fan tray. Fan trays can normally be swapped while the element runs.
3. Check and replace the air filter, and make sure nothing blocks the air inlet.
4. If the part will take hours to arrive, move gold services to another path.

## Close

Temperature is back to its usual level and stays there for two hours, with no further card resets.
