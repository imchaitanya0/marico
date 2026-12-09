-- Marico telecalling prototype: PostgreSQL schema.
-- Reference data (seeded once from the workbook), then operational data written by the running system.
-- Money is NUMERIC(14,2); times are DATE / TIME / TIMESTAMP (naive, local business time); JSON is JSONB.

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- ---------------- reference data ----------------
CREATE TABLE IF NOT EXISTS retailers (
    retailer_id             TEXT PRIMARY KEY,
    name                    TEXT NOT NULL,
    city                    TEXT NOT NULL,
    state                   TEXT NOT NULL,
    language                TEXT NOT NULL,
    outlet_type             TEXT NOT NULL,
    segment                 TEXT NOT NULL,
    distributor_id          TEXT NOT NULL,
    contact_id              TEXT NOT NULL,
    estimated_monthly_sales NUMERIC(14,2) NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_retailers_distributor ON retailers(distributor_id);

CREATE TABLE IF NOT EXISTS products (
    sku           TEXT PRIMARY KEY,
    brand         TEXT NOT NULL,
    name          TEXT NOT NULL,
    pack_size     TEXT NOT NULL,
    category      TEXT NOT NULL,
    mrp           NUMERIC(12,2) NOT NULL CHECK (mrp >= 0),
    billing_price NUMERIC(12,2) NOT NULL CHECK (billing_price >= 0),
    selling_unit  TEXT NOT NULL,
    moq           INTEGER NOT NULL CHECK (moq >= 1)
);

CREATE TABLE IF NOT EXISTS distributor_inventory (
    distributor_id  TEXT NOT NULL,
    sku             TEXT NOT NULL REFERENCES products(sku),
    units           INTEGER NOT NULL CHECK (units >= 0),
    reported_status TEXT NOT NULL,
    last_updated    DATE NOT NULL,
    PRIMARY KEY (distributor_id, sku)
);

CREATE TABLE IF NOT EXISTS purchase_history (
    transaction_id        TEXT PRIMARY KEY,
    retailer_id           TEXT NOT NULL REFERENCES retailers(retailer_id),
    sku                   TEXT NOT NULL REFERENCES products(sku),
    order_date            DATE NOT NULL,
    last_order_qty        INTEGER NOT NULL,
    previous_order_qty    INTEGER NOT NULL,
    avg_monthly_qty       INTEGER NOT NULL,
    days_since_last_order INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_history_retailer ON purchase_history(retailer_id);

CREATE TABLE IF NOT EXISTS retailer_preferences (
    retailer_id         TEXT PRIMARY KEY REFERENCES retailers(retailer_id),
    window_start        TIME NOT NULL,
    window_end          TIME NOT NULL,
    language            TEXT NOT NULL,
    brands              TEXT NOT NULL,         -- comma separated
    frequency_days      INTEGER NOT NULL,
    typical_order_value NUMERIC(14,2) NOT NULL,
    cross_sell          TEXT NOT NULL,
    do_not_call         BOOLEAN NOT NULL
);

CREATE TABLE IF NOT EXISTS call_scenarios (
    scenario_id        TEXT PRIMARY KEY,
    name               TEXT NOT NULL,
    setup              TEXT NOT NULL,
    expected_behaviour TEXT NOT NULL,
    pass_criteria      TEXT NOT NULL
);

-- ---------------- operational data ----------------
CREATE TABLE IF NOT EXISTS suppression (
    retailer_id      TEXT PRIMARY KEY,
    dnc              BOOLEAN NOT NULL DEFAULT FALSE,
    suppressed_until TIMESTAMP
);

CREATE TABLE IF NOT EXISTS orders (
    seq                                 BIGINT GENERATED ALWAYS AS IDENTITY,
    order_id                            TEXT PRIMARY KEY,
    call_id                             TEXT NOT NULL,
    retailer_id                         TEXT NOT NULL REFERENCES retailers(retailer_id),
    distributor_id                      TEXT NOT NULL,
    status                              TEXT NOT NULL,
    version                             INTEGER NOT NULL,
    subject_to_distributor_confirmation BOOLEAN NOT NULL DEFAULT FALSE,
    stock_as_of                         DATE,
    idempotency_key                     TEXT UNIQUE,   -- one confirmed order version is submitted once
    oms_ack_id                          TEXT,
    oms_reason                          TEXT,
    order_value                         NUMERIC(14,2) NOT NULL,
    updated_at                          TIMESTAMP NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_orders_call ON orders(call_id);
CREATE INDEX IF NOT EXISTS ix_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS ix_orders_retailer ON orders(retailer_id);

CREATE TABLE IF NOT EXISTS order_lines (
    order_id   TEXT NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    pos        SMALLINT NOT NULL,
    sku        TEXT NOT NULL REFERENCES products(sku),
    qty        INTEGER NOT NULL CHECK (qty > 0),
    unit_price NUMERIC(12,2) NOT NULL,
    line_value NUMERIC(14,2) NOT NULL,
    PRIMARY KEY (order_id, sku)
);

CREATE TABLE IF NOT EXISTS tasks (
    task_id     TEXT PRIMARY KEY,
    type        TEXT NOT NULL,
    retailer_id TEXT NOT NULL REFERENCES retailers(retailer_id),
    call_id     TEXT NOT NULL,
    priority    TEXT NOT NULL,
    reason      TEXT NOT NULL,
    details     TEXT NOT NULL,
    due_at      TIMESTAMP,
    owner_queue TEXT NOT NULL,
    created_at  TIMESTAMP NOT NULL,
    status      TEXT NOT NULL,
    owner       TEXT,
    outcome     TEXT,
    history     JSONB NOT NULL              -- [[status, iso_ts], ...]
);
CREATE INDEX IF NOT EXISTS ix_tasks_queue ON tasks(owner_queue, status);
CREATE INDEX IF NOT EXISTS ix_tasks_call ON tasks(call_id);

CREATE TABLE IF NOT EXISTS calls (
    seq         BIGINT GENERATED ALWAYS AS IDENTITY,
    call_id     TEXT PRIMARY KEY,
    retailer_id TEXT NOT NULL REFERENCES retailers(retailer_id),
    started_at  TIMESTAMP NOT NULL,
    ended_at    TIMESTAMP,
    end_reason  TEXT,
    language    TEXT
);
CREATE INDEX IF NOT EXISTS ix_calls_retailer ON calls(retailer_id);

CREATE TABLE IF NOT EXISTS call_turns (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    call_id    TEXT NOT NULL REFERENCES calls(call_id),
    role       TEXT NOT NULL,              -- agent | retailer
    text       TEXT NOT NULL,
    confidence DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS ix_turns_call ON call_turns(call_id);

CREATE TABLE IF NOT EXISTS events (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    call_id     TEXT NOT NULL,
    retailer_id TEXT,
    event_type  TEXT NOT NULL,
    ts          TIMESTAMP NOT NULL,
    latency_ms  DOUBLE PRECISION,
    payload     JSONB NOT NULL             -- full event
);
CREATE INDEX IF NOT EXISTS ix_events_call ON events(call_id);
CREATE INDEX IF NOT EXISTS ix_events_type ON events(event_type);
