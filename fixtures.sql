-- All users, documents and timestamps are fictional. Times are UTC epoch seconds.
PRAGMA foreign_keys = ON;
CREATE TABLE users (
    user_id TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1))
);
CREATE TABLE memberships (
    user_id TEXT REFERENCES users,
    role TEXT NOT NULL,
    PRIMARY KEY (user_id, role)
);
CREATE TABLE documents (
    doc_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    required_role TEXT NOT NULL
);
CREATE TABLE grants (
    user_id TEXT REFERENCES users,
    doc_id TEXT REFERENCES documents,
    starts INTEGER NOT NULL,
    ends INTEGER NOT NULL CHECK (ends > starts),
    PRIMARY KEY (user_id, doc_id, starts)
);
CREATE TABLE audit (
    request_id INTEGER PRIMARY KEY,
    user_id TEXT NOT NULL,
    at_utc INTEGER NOT NULL,
    policy TEXT NOT NULL,
    result_count INTEGER NOT NULL
);
CREATE TABLE audit_hits (
    request_id INTEGER REFERENCES audit,
    position INTEGER NOT NULL,
    doc_id TEXT NOT NULL,
    basis TEXT NOT NULL,
    PRIMARY KEY (request_id, position)
);

INSERT INTO users VALUES ('alex',1), ('jo',1), ('pat',1), ('lee',0);
INSERT INTO memberships VALUES
    ('alex','staff'), ('jo','staff'), ('jo','responder'),
    ('pat','staff'), ('pat','counsel'), ('lee','staff'), ('lee','responder');
INSERT INTO documents VALUES
    ('GEN-01','Orion service bulletin','The service is back online.','staff'),
    ('SEC-07','Orion outage notes','The response team is reviewing a configuration change.','responder'),
    ('LAW-03','Orion outage update','The legal team is reviewing a draft notice.','counsel'),
    ('GEN-02','Benefits enrollment','The enrollment period closes Friday.','staff');
INSERT INTO grants VALUES
    ('alex','SEC-07',CAST(strftime('%s','2027-01-15 09:00:00') AS INTEGER),CAST(strftime('%s','2027-01-15 10:00:00') AS INTEGER)),
    ('lee','LAW-03',CAST(strftime('%s','2027-01-15 09:00:00') AS INTEGER),CAST(strftime('%s','2027-01-15 10:00:00') AS INTEGER));
