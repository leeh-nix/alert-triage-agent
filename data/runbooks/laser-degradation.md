# Laser degradation

> Synthetic runbook, written for this project.

## Symptoms

A minor signal_degraded alarm on a receiving port, often hours before anything breaks. Bit error rate rises slowly. If nobody acts, it ends in loss_of_signal and a service outage that looks like a fibre cut.

## Confirm

1. Plot rx_power_dbm on the alarming port over 6 to 12 hours. A steady slide means a fading source; a single step means a cut or a bend.
2. Plot tx_power_dbm on the port at the other end of the link. If it slides too, that transmitter is the cause. If it is steady, suspect the fibre or a dirty connector.

## Act

1. Open a ticket on the transmitting port, not on the port that raised the alarm.
2. Replace the optical module at the transmitting end. While the link still works, do it in a maintenance window; if it has failed, do it now.
3. Clean and inspect both connectors while the module is out. Follow the optical safety runbook.

## Close

Transmit and receive power are steady for 24 hours and bit error rate is back under 1e-9.
