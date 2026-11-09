CREATE TABLE IF NOT EXISTS security_incidents (
    id SERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ DEFAULT NOW(),

    log_type TEXT NOT NULL,
    source_host TEXT,

    raw_log_message TEXT NOT NULL,

    analysis_result JSONB NOT NULL,
    severity TEXT,
    event_timestamp TIMESTAMPTZ,

    CONSTRAINT valid_log_type CHECK (log_type IN ('system', 'web', 'application'))
);

CREATE INDEX IF NOT EXISTS idx_log_type ON security_incidents(log_type);
CREATE INDEX IF NOT EXISTS idx_severity ON security_incidents(severity);
CREATE INDEX IF NOT EXISTS idx_created_at ON security_incidents(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_source_host ON security_incidents(source_host);
CREATE INDEX IF NOT EXISTS idx_event_timestamp ON security_incidents(event_timestamp);

-- /search/ip/{ip} filters on analysis_result->>'source_ip', a text expression.
-- The GIN index below is on analysis_result->'source_ip' (jsonb) and cannot
-- serve that comparison, so the endpoint was a sequential scan of the table.
CREATE INDEX IF NOT EXISTS idx_analysis_source_ip_text
    ON security_incidents ((analysis_result->>'source_ip'));

CREATE INDEX IF NOT EXISTS idx_analysis_source_ip ON security_incidents USING gin ((analysis_result->'source_ip'));
CREATE INDEX IF NOT EXISTS idx_analysis_attack_type ON security_incidents USING gin ((analysis_result->'attack_type'));

\dt
