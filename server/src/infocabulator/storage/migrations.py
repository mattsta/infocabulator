"""Ordered schema migrations. Append only — never edit a released entry."""

MIGRATIONS: list[str] = [
    # 1 — M1 foundation
    """
    CREATE TABLE meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );

    CREATE TABLE items (
        key           TEXT PRIMARY KEY,
        kind          TEXT NOT NULL,
        url           TEXT NOT NULL,
        title         TEXT,
        title_source  TEXT,
        channel       TEXT,
        thumbnail_url TEXT,
        duration_sec  INTEGER,
        progress_sec  INTEGER,
        status        TEXT NOT NULL DEFAULT 'inbox',
        priority      INTEGER NOT NULL DEFAULT 0,
        notes         TEXT NOT NULL DEFAULT '',
        resolution    TEXT NOT NULL DEFAULT 'pending',
        added_at      TEXT NOT NULL,
        updated_at    TEXT NOT NULL,
        last_seen_at  TEXT
    );

    CREATE TABLE agents (
        agent_id     TEXT PRIMARY KEY,
        label        TEXT NOT NULL DEFAULT '',
        browser      TEXT NOT NULL DEFAULT '',
        last_seen_at TEXT NOT NULL
    );

    CREATE TABLE windows (
        agent_id     TEXT NOT NULL REFERENCES agents(agent_id) ON DELETE CASCADE,
        window_uid   TEXT NOT NULL,
        name         TEXT NOT NULL DEFAULT '',
        purpose      TEXT NOT NULL DEFAULT '',
        is_open      INTEGER NOT NULL DEFAULT 1,
        focused      INTEGER NOT NULL DEFAULT 0,
        incognito    INTEGER NOT NULL DEFAULT 0,
        last_seen_at TEXT NOT NULL,
        PRIMARY KEY (agent_id, window_uid)
    );

    CREATE TABLE placements (
        agent_id      TEXT NOT NULL,
        tab_uid       TEXT NOT NULL,
        window_uid    TEXT NOT NULL,
        item_key      TEXT NOT NULL REFERENCES items(key) ON DELETE CASCADE,
        idx           INTEGER NOT NULL,
        url           TEXT NOT NULL,
        raw_title     TEXT NOT NULL DEFAULT '',
        pinned        INTEGER NOT NULL DEFAULT 0,
        discarded     INTEGER NOT NULL DEFAULT 0,
        active        INTEGER NOT NULL DEFAULT 0,
        last_accessed TEXT,
        seen_at       TEXT NOT NULL,
        PRIMARY KEY (agent_id, tab_uid),
        FOREIGN KEY (agent_id, window_uid) REFERENCES windows(agent_id, window_uid)
            ON DELETE CASCADE
    );
    CREATE INDEX placements_item ON placements(item_key);
    CREATE INDEX placements_window ON placements(agent_id, window_uid, idx);

    CREATE TABLE tags (
        path        TEXT PRIMARY KEY,
        color       TEXT,
        description TEXT NOT NULL DEFAULT '',
        created_at  TEXT NOT NULL
    );

    CREATE TABLE item_tags (
        item_key TEXT NOT NULL REFERENCES items(key) ON DELETE CASCADE,
        tag_path TEXT NOT NULL REFERENCES tags(path) ON DELETE CASCADE ON UPDATE CASCADE,
        PRIMARY KEY (item_key, tag_path)
    );

    CREATE TABLE jobs (
        item_key   TEXT NOT NULL REFERENCES items(key) ON DELETE CASCADE,
        kind       TEXT NOT NULL DEFAULT 'metadata',
        attempts   INTEGER NOT NULL DEFAULT 0,
        next_at    TEXT NOT NULL,
        last_error TEXT,
        PRIMARY KEY (item_key, kind)
    );
    CREATE INDEX jobs_due ON jobs(next_at);

    CREATE VIRTUAL TABLE items_fts USING fts5(
        key UNINDEXED, title, channel, url, tags, notes,
        tokenize = 'trigram'
    );
    """,
    # 2 — M2: published date; videos now also need a duration to count as resolved
    """
    ALTER TABLE items ADD COLUMN published_at TEXT;
    UPDATE items SET resolution = 'pending'
        WHERE kind = 'video' AND resolution = 'resolved' AND duration_sec IS NULL;
    """,
    # 3 — ADR-0008: durations no longer fetched externally; undo migration 2's re-queue
    """
    UPDATE items SET resolution = 'resolved'
        WHERE kind = 'video' AND resolution = 'pending'
          AND title IS NOT NULL AND channel IS NOT NULL;
    DELETE FROM jobs WHERE item_key IN (SELECT key FROM items WHERE resolution != 'pending');
    """,
    # 4 — M3: saved views ("points of view") and indexes for organizing queries
    """
    CREATE TABLE views (
        name        TEXT PRIMARY KEY,
        query       TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL
    );
    CREATE INDEX items_status ON items(status, added_at);
    CREATE INDEX item_tags_tag ON item_tags(tag_path);
    """,
    # 5 — M3.1: saved views remember their dashboard columns
    """
    ALTER TABLE views ADD COLUMN columns TEXT NOT NULL DEFAULT '';
    """,
    # 6 — M4: machine provenance, sightings, paired devices, offline command outbox
    """
    ALTER TABLE agents ADD COLUMN machine TEXT NOT NULL DEFAULT '';
    ALTER TABLE agents ADD COLUMN platform TEXT NOT NULL DEFAULT '';
    ALTER TABLE agents ADD COLUMN remote_addr TEXT NOT NULL DEFAULT '';
    ALTER TABLE agents ADD COLUMN first_seen_at TEXT;
    UPDATE agents SET first_seen_at = last_seen_at;

    CREATE TABLE item_sightings (
        item_key      TEXT NOT NULL REFERENCES items(key) ON DELETE CASCADE,
        agent_id      TEXT NOT NULL REFERENCES agents(agent_id) ON DELETE CASCADE,
        first_seen_at TEXT NOT NULL,
        last_seen_at  TEXT NOT NULL,
        PRIMARY KEY (item_key, agent_id)
    );
    INSERT OR IGNORE INTO item_sightings (item_key, agent_id, first_seen_at, last_seen_at)
        SELECT item_key, agent_id, min(seen_at), max(seen_at) FROM placements
        GROUP BY item_key, agent_id;

    CREATE TABLE devices (
        name         TEXT PRIMARY KEY,
        token_hash   TEXT NOT NULL UNIQUE,
        created_at   TEXT NOT NULL,
        last_used_at TEXT,
        revoked_at   TEXT
    );

    CREATE TABLE outbox (
        command_id  TEXT PRIMARY KEY,
        agent_id    TEXT NOT NULL,
        command     TEXT NOT NULL,
        created_at  TEXT NOT NULL,
        expires_at  TEXT NOT NULL
    );
    CREATE INDEX outbox_agent ON outbox(agent_id, created_at);
    """,
    # 7 — M5: stashes (named collections of closed tabs, restorable anywhere)
    """
    CREATE TABLE stashes (
        id         INTEGER PRIMARY KEY,
        name       TEXT NOT NULL UNIQUE,
        purpose    TEXT NOT NULL DEFAULT '',
        source     TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE stash_items (
        stash_id   INTEGER NOT NULL REFERENCES stashes(id) ON DELETE CASCADE,
        item_key   TEXT NOT NULL REFERENCES items(key) ON DELETE CASCADE,
        idx        INTEGER NOT NULL,
        url        TEXT NOT NULL,
        pinned     INTEGER NOT NULL DEFAULT 0,
        stashed_at TEXT NOT NULL,
        PRIMARY KEY (stash_id, item_key)
    );
    CREATE INDEX stash_items_item ON stash_items(item_key);
    """,
    # 8 — ground-truth times: when a tab was opened (stamped by the extension from now on)
    #     and when it was last viewed (Firefox lastAccessed), kept on the item so they
    #     survive closing and stashing
    """
    ALTER TABLE items ADD COLUMN first_opened_at TEXT;
    ALTER TABLE items ADD COLUMN last_viewed_at TEXT;
    ALTER TABLE placements ADD COLUMN created_at TEXT;
    UPDATE items SET last_viewed_at = (
        SELECT max(p.last_accessed) FROM placements p WHERE p.item_key = items.key
    );
    CREATE INDEX items_last_viewed ON items(last_viewed_at);
    """,
    # 9 — M6: attention / watch time, snoozing, and the activity log
    """
    ALTER TABLE items ADD COLUMN focus_sec INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE items ADD COLUMN watch_sec INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE items ADD COLUMN snoozed_until TEXT;

    CREATE TABLE events (
        id       INTEGER PRIMARY KEY,
        at       TEXT NOT NULL,
        kind     TEXT NOT NULL,
        item_key TEXT REFERENCES items(key) ON DELETE CASCADE,
        agent_id TEXT,
        amount   INTEGER NOT NULL DEFAULT 0,  -- seconds for watched/focused, else 0
        detail   TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX events_at ON events(at);
    CREATE INDEX events_item ON events(item_key, at);
    """,
    # 10 — M7.1/7.2: captured page content (ADR-0010/0011). What gets written depends on the
    #      retention level; raw HTML is never stored.
    """
    CREATE TABLE captures (
        item_key         TEXT NOT NULL REFERENCES items(key) ON DELETE CASCADE,
        source           TEXT NOT NULL,          -- page | youtube | pdf
        url              TEXT NOT NULL,
        captured_at      TEXT NOT NULL,
        content_hash     TEXT NOT NULL,
        word_count       INTEGER NOT NULL DEFAULT 0,
        language         TEXT,
        retention        TEXT NOT NULL,
        pipeline_version INTEGER NOT NULL,
        captures         INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY (item_key, source)
    );
    CREATE TABLE content_text (
        item_key TEXT NOT NULL REFERENCES items(key) ON DELETE CASCADE,
        source   TEXT NOT NULL,
        text     TEXT NOT NULL,
        PRIMARY KEY (item_key, source)
    );
    CREATE TABLE content_meta (
        item_key     TEXT NOT NULL REFERENCES items(key) ON DELETE CASCADE,
        source       TEXT NOT NULL,
        title        TEXT,
        author       TEXT,
        published    TEXT,
        description  TEXT,
        site_name    TEXT,
        headings     TEXT NOT NULL DEFAULT '[]',   -- JSON list
        phrases      TEXT NOT NULL DEFAULT '[]',   -- JSON list
        schema_types TEXT NOT NULL DEFAULT '[]',   -- JSON list
        PRIMARY KEY (item_key, source)
    );
    CREATE TABLE fingerprints (
        item_key     TEXT NOT NULL REFERENCES items(key) ON DELETE CASCADE,
        source       TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        minhash      BLOB NOT NULL,
        PRIMARY KEY (item_key, source)
    );
    CREATE INDEX fingerprints_hash ON fingerprints(content_hash);
    CREATE TABLE links (
        from_key TEXT NOT NULL REFERENCES items(key) ON DELETE CASCADE,
        to_url   TEXT NOT NULL,
        to_key   TEXT NOT NULL,                    -- target identity (maybe not an item yet)
        PRIMARY KEY (from_key, to_url)
    );
    CREATE INDEX links_to ON links(to_key);
    CREATE TABLE site_policies (
        site      TEXT PRIMARY KEY,                -- host without www., suffix-matched
        retention TEXT NOT NULL
    );
    CREATE VIRTUAL TABLE content_fts USING fts5(
        item_key UNINDEXED, source UNINDEXED, body, tokenize = 'trigram'
    );
    """,  # 11 — M7.6: embeddings. chunk = -1 with source 'item' is the pooled item vector.
    """
    CREATE TABLE vectors (
        item_key         TEXT NOT NULL REFERENCES items(key) ON DELETE CASCADE,
        source           TEXT NOT NULL,     -- page | youtube | pdf | transcript | title | item
        chunk            INTEGER NOT NULL,  -- position; -1 = pooled
        profile          TEXT NOT NULL,
        pipeline_version INTEGER NOT NULL,
        span_start       INTEGER,
        span_end         INTEGER,
        label            TEXT NOT NULL DEFAULT '',  -- nearest heading (kept at full/digest only)
        vec              BLOB NOT NULL,             -- float32, unit length
        PRIMARY KEY (item_key, source, chunk, profile)
    );
    CREATE INDEX vectors_profile ON vectors(profile, chunk);
    """,
    # 12 — M7.7–7.9: discovery decisions, topic runs, summaries
    """
    CREATE TABLE decisions (
        kind         TEXT NOT NULL,      -- together | same-content | linked | topic
        members_hash TEXT NOT NULL,      -- sha256 of the sorted member keys
        status       TEXT NOT NULL,      -- accepted | dismissed
        label        TEXT NOT NULL DEFAULT '',
        decided_at   TEXT NOT NULL,
        PRIMARY KEY (kind, members_hash)
    );
    CREATE TABLE topic_runs (
        id         INTEGER PRIMARY KEY,
        created_at TEXT NOT NULL,
        profile    TEXT NOT NULL,
        params     TEXT NOT NULL,         -- JSON
        items      INTEGER NOT NULL,
        noise      INTEGER NOT NULL
    );
    CREATE TABLE topics (
        run_id    INTEGER NOT NULL REFERENCES topic_runs(id) ON DELETE CASCADE,
        cluster   INTEGER NOT NULL,
        name      TEXT NOT NULL,          -- c-TF-IDF terms
        label     TEXT NOT NULL DEFAULT '',  -- optional LLM label
        cohesion  REAL NOT NULL,
        stability REAL,
        PRIMARY KEY (run_id, cluster)
    );
    CREATE TABLE topic_members (
        run_id     INTEGER NOT NULL REFERENCES topic_runs(id) ON DELETE CASCADE,
        cluster    INTEGER NOT NULL,       -- -1 = no clear topic
        item_key   TEXT NOT NULL REFERENCES items(key) ON DELETE CASCADE,
        typicality REAL NOT NULL,          -- cosine to the cluster centroid
        PRIMARY KEY (run_id, item_key)
    );
    CREATE INDEX topic_members_cluster ON topic_members(run_id, cluster);
    ALTER TABLE content_meta ADD COLUMN summary TEXT;   -- kept at `full` only
    """,
    # 13 — a page may belong to several topics: core members from clustering, plus
    # "also fits" members whose best section is as close as the topic's typical core
    """
    CREATE TABLE topic_members_v13 (
        run_id     INTEGER NOT NULL REFERENCES topic_runs(id) ON DELETE CASCADE,
        cluster    INTEGER NOT NULL,       -- -1 = no clear topic
        item_key   TEXT NOT NULL REFERENCES items(key) ON DELETE CASCADE,
        typicality REAL NOT NULL,          -- cosine to the cluster centroid
        via        TEXT NOT NULL DEFAULT 'core',   -- core | also
        section    TEXT NOT NULL DEFAULT '',       -- the matching section (also)
        PRIMARY KEY (run_id, cluster, item_key)
    );
    INSERT INTO topic_members_v13 (run_id, cluster, item_key, typicality)
        SELECT run_id, cluster, item_key, typicality FROM topic_members;
    DROP TABLE topic_members;
    ALTER TABLE topic_members_v13 RENAME TO topic_members;
    CREATE INDEX topic_members_cluster ON topic_members(run_id, cluster);
    CREATE INDEX topic_members_item ON topic_members(run_id, item_key);
    """,
    # 14 — a map that stays put: positions are kept per page (closing a tab moves nothing);
    # topics keep a stable identity across runs (matched by shared pages)
    """
    CREATE TABLE map_positions (
        profile   TEXT NOT NULL,
        item_key  TEXT NOT NULL REFERENCES items(key) ON DELETE CASCADE,
        x         REAL NOT NULL,          -- [0, 1]
        y         REAL NOT NULL,
        how       TEXT NOT NULL,          -- layout | placed (among its neighbours)
        placed_at TEXT NOT NULL,
        PRIMARY KEY (profile, item_key)
    );
    ALTER TABLE topics ADD COLUMN stable_id INTEGER;
    """,
    # 15 — the action journal: what each user action did, so it can be undone (M9.2)
    """
    CREATE TABLE action_log (
        id        INTEGER PRIMARY KEY,
        at        TEXT NOT NULL,
        kind      TEXT NOT NULL,          -- stash | keep-one | close-tab | tag | decide …
        summary   TEXT NOT NULL,
        payload   TEXT NOT NULL,          -- JSON: closed tabs, stash, tags, decision
        undone_at TEXT
    );
    CREATE INDEX action_log_at ON action_log(at);
    """,
]
