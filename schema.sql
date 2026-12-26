CREATE TABLE IF NOT EXISTS races (
    id TEXT PRIMARY KEY,
    race_date TEXT NOT NULL,
    track TEXT NOT NULL,
    race_number INTEGER NOT NULL,
    title TEXT NOT NULL,
    distance_m INTEGER,
    surface TEXT DEFAULT '',
    start_time TEXT DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS horses (
    id TEXT PRIMARY KEY,
    race_id TEXT NOT NULL,
    number TEXT NOT NULL,
    gate INTEGER,
    name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    weight_kg REAL,
    rating REAL,
    form_string TEXT,
    recent_digits TEXT DEFAULT '[]',
    days_since_last INTEGER,
    best_time_sec REAL,
    s20_score INTEGER,
    jockey TEXT DEFAULT '',
    trainer TEXT DEFAULT '',
    owner TEXT DEFAULT '',
    card_source TEXT DEFAULT '',
    scratched INTEGER DEFAULT 0,
    last_seen_at TEXT DEFAULT '',
    FOREIGN KEY (race_id) REFERENCES races(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS odds_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    race_id TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    source TEXT NOT NULL,
    raw_odds REAL,
    raw_pct REAL,
    captured_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_races_date ON races(race_date);
CREATE INDEX IF NOT EXISTS idx_horses_race ON horses(race_id);
CREATE INDEX IF NOT EXISTS idx_odds_race_source ON odds_snapshots(race_id, source, captured_at);
CREATE INDEX IF NOT EXISTS idx_odds_captured ON odds_snapshots(captured_at);
