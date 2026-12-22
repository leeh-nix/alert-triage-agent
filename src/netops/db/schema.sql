-- NMS database schema (see docs/PLAN.md §5).
-- Alarm fields follow the ITU-T X.733 alarm model in spirit:
-- perceived severity, event type, probable cause.
-- Timestamps are ISO-8601 UTC strings ("2026-01-01T09:00:00Z"); they sort correctly as text.
-- Ground truth is NEVER stored here: the agent can query this database.

CREATE TABLE IF NOT EXISTS network_elements (
    ne_id       TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    ne_type     TEXT NOT NULL CHECK (ne_type IN
                ('core_router', 'agg_switch', 'roadm', 'olt', 'ont', 'gnodeb')),
    site        TEXT NOT NULL,
    region      TEXT NOT NULL,
    model       TEXT NOT NULL,
    sw_version  TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('up', 'down', 'unreachable'))
);

CREATE TABLE IF NOT EXISTS ports (
    port_id      TEXT PRIMARY KEY,
    ne_id        TEXT NOT NULL REFERENCES network_elements(ne_id),
    port_type    TEXT NOT NULL CHECK (port_type IN ('optical', 'ethernet', 'radio')),
    admin_status TEXT NOT NULL CHECK (admin_status IN ('up', 'down')),
    oper_status  TEXT NOT NULL CHECK (oper_status IN ('up', 'down'))
);

CREATE TABLE IF NOT EXISTS links (
    link_id       TEXT PRIMARY KEY,
    a_port        TEXT NOT NULL REFERENCES ports(port_id),
    b_port        TEXT NOT NULL REFERENCES ports(port_id),
    medium        TEXT NOT NULL CHECK (medium IN ('fibre', 'microwave', 'copper')),
    capacity_gbps REAL NOT NULL,
    length_km     REAL NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('up', 'down'))
);

CREATE TABLE IF NOT EXISTS services (
    service_id   TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    customer     TEXT NOT NULL,
    service_type TEXT NOT NULL,
    priority     TEXT NOT NULL CHECK (priority IN ('gold', 'silver', 'bronze'))
);

-- Ordered path of each service, from its access end towards the core.
CREATE TABLE IF NOT EXISTS service_hops (
    service_id TEXT NOT NULL REFERENCES services(service_id),
    hop_index  INTEGER NOT NULL,
    link_id    TEXT NOT NULL REFERENCES links(link_id),
    PRIMARY KEY (service_id, hop_index)
);

CREATE TABLE IF NOT EXISTS alarms (
    alarm_id       TEXT PRIMARY KEY,
    ne_id          TEXT NOT NULL REFERENCES network_elements(ne_id),
    port_id        TEXT REFERENCES ports(port_id),       -- NULL for NE-level alarms
    raised_at      TEXT NOT NULL,
    cleared_at     TEXT,                                 -- NULL while active
    severity       TEXT NOT NULL CHECK (severity IN
                   ('critical', 'major', 'minor', 'warning', 'cleared')),
    event_type     TEXT NOT NULL CHECK (event_type IN
                   ('communications', 'equipment', 'environmental',
                    'quality_of_service', 'processing')),
    probable_cause TEXT NOT NULL,
    description    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kpis (
    ne_id   TEXT NOT NULL REFERENCES network_elements(ne_id),
    port_id TEXT REFERENCES ports(port_id),              -- NULL for NE-level metrics
    ts      TEXT NOT NULL,
    metric  TEXT NOT NULL CHECK (metric IN
            ('rx_power_dbm', 'tx_power_dbm', 'temperature_c', 'cpu_pct',
             'utilization_pct', 'packet_loss_pct', 'latency_ms', 'ber')),
    value   REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id         TEXT PRIMARY KEY,
    created_at        TEXT NOT NULL,
    title             TEXT NOT NULL,
    root_cause_entity TEXT NOT NULL,
    summary           TEXT NOT NULL,
    status            TEXT NOT NULL,
    approved_by       TEXT
);

-- The alarms a ticket rests on.
CREATE TABLE IF NOT EXISTS ticket_alarms (
    ticket_id TEXT NOT NULL REFERENCES tickets(ticket_id),
    alarm_id  TEXT NOT NULL REFERENCES alarms(alarm_id),
    PRIMARY KEY (ticket_id, alarm_id)
);

-- Acknowledged = someone has seen it and is on it. The alarm itself stays active.
CREATE TABLE IF NOT EXISTS alarm_acks (
    alarm_id        TEXT PRIMARY KEY REFERENCES alarms(alarm_id),
    acknowledged_at TEXT NOT NULL,
    acknowledged_by TEXT NOT NULL
);

-- Indexes for the queries the read tools will make (Day 2).
CREATE INDEX IF NOT EXISTS idx_ports_ne        ON ports(ne_id);
CREATE INDEX IF NOT EXISTS idx_links_a         ON links(a_port);
CREATE INDEX IF NOT EXISTS idx_links_b         ON links(b_port);
CREATE INDEX IF NOT EXISTS idx_hops_link       ON service_hops(link_id);
CREATE INDEX IF NOT EXISTS idx_alarms_ne_time  ON alarms(ne_id, raised_at);
CREATE INDEX IF NOT EXISTS idx_alarms_time     ON alarms(raised_at);
CREATE INDEX IF NOT EXISTS idx_kpis_lookup     ON kpis(ne_id, metric, ts);
