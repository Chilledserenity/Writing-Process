-- Source library schema v1 (spec §10.1). Timestamps are UTC ISO-8601; media times are integer ms.
CREATE TABLE library_root(
  id TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, added_at TEXT NOT NULL);

CREATE TABLE document(
  id TEXT PRIMARY KEY, title TEXT, authors TEXT, year TEXT, edition TEXT, publisher TEXT,
  doi TEXT, isbn TEXT, language TEXT DEFAULT 'en',
  metadata_status TEXT NOT NULL DEFAULT 'unconfirmed' CHECK(metadata_status IN('unconfirmed','confirmed')),
  extracted_metadata TEXT, created_at TEXT NOT NULL);

CREATE TABLE document_version(
  id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES document(id),
  sha256 TEXT NOT NULL UNIQUE, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
  page_count INTEGER, encrypted INTEGER NOT NULL DEFAULT 0,
  file_status TEXT NOT NULL DEFAULT 'ok' CHECK(file_status IN('ok','missing','changed')),
  created_at TEXT NOT NULL);

CREATE TABLE path_alias(
  id TEXT PRIMARY KEY, version_id TEXT NOT NULL REFERENCES document_version(id),
  path TEXT NOT NULL UNIQUE, is_primary INTEGER NOT NULL DEFAULT 0, last_seen TEXT NOT NULL);

CREATE TABLE extraction_run(
  id TEXT PRIMARY KEY, version_id TEXT NOT NULL REFERENCES document_version(id),
  revision INTEGER NOT NULL, engine TEXT NOT NULL, engine_version TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL, finished_at TEXT,
  UNIQUE(version_id, revision));

CREATE TABLE page(
  extraction_id TEXT NOT NULL REFERENCES extraction_run(id), page_index INTEGER NOT NULL,
  pdf_label TEXT, printed_label TEXT, printed_label_confirmed INTEGER NOT NULL DEFAULT 0,
  width REAL, height REAL, rotation INTEGER DEFAULT 0, mediabox TEXT, cropbox TEXT,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK(status IN('pending','native_ok','ocr_ok','needs_review','failed','no_text_confirmed')),
  status_reason TEXT, raw_text TEXT, norm_text TEXT, error TEXT,
  PRIMARY KEY(extraction_id, page_index));

CREATE TABLE block(
  extraction_id TEXT NOT NULL REFERENCES extraction_run(id), seq INTEGER NOT NULL,
  page_index INTEGER NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL, norm_text TEXT NOT NULL,
  tok_start INTEGER NOT NULL, tok_end INTEGER NOT NULL, order_uncertain INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(extraction_id, seq));

CREATE TABLE sentence(
  extraction_id TEXT NOT NULL REFERENCES extraction_run(id), seq INTEGER NOT NULL,
  role TEXT NOT NULL, text TEXT NOT NULL, norm_text TEXT NOT NULL,
  page_start INTEGER NOT NULL, page_end INTEGER NOT NULL,
  tok_start INTEGER NOT NULL, tok_end INTEGER NOT NULL,
  PRIMARY KEY(extraction_id, seq));

-- tok_end bounds are inclusive everywhere. Geometry: PDF user space (points, origin bottom-left
-- of the unrotated page, MediaBox coordinates), rectangle [x0,y0,x1,y1].
CREATE TABLE token(
  extraction_id TEXT NOT NULL REFERENCES extraction_run(id), seq INTEGER NOT NULL,
  sentence_seq INTEGER NOT NULL, block_seq INTEGER NOT NULL, page_index INTEGER NOT NULL,
  line_no INTEGER NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL, norm TEXT NOT NULL,
  x0 REAL, y0 REAL, x1 REAL, y1 REAL,
  PRIMARY KEY(extraction_id, seq));
CREATE INDEX token_page ON token(extraction_id, page_index);

CREATE VIRTUAL TABLE block_fts USING fts5(norm_text, extraction_id UNINDEXED, seq UNINDEXED,
  tokenize='unicode61 remove_diacritics 2');

CREATE TABLE audio_track(
  id TEXT PRIMARY KEY, version_id TEXT NOT NULL REFERENCES document_version(id),
  seq INTEGER NOT NULL DEFAULT 0, chapter_label TEXT, page_start INTEGER, page_end INTEGER,
  path TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
  duration_ms INTEGER, format TEXT, transcript_path TEXT, transcript_sha256 TEXT,
  language TEXT DEFAULT 'en', file_status TEXT NOT NULL DEFAULT 'ok', created_at TEXT NOT NULL);

CREATE TABLE alignment_run(
  id TEXT PRIMARY KEY, track_id TEXT NOT NULL REFERENCES audio_track(id),
  extraction_id TEXT NOT NULL REFERENCES extraction_run(id),
  cache_key TEXT NOT NULL, engine TEXT NOT NULL, settings TEXT NOT NULL, mapping_version INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', stats TEXT, is_current INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL);
CREATE INDEX alignment_track ON alignment_run(track_id, is_current);

CREATE TABLE cue(
  alignment_id TEXT NOT NULL REFERENCES alignment_run(id), seq INTEGER NOT NULL,
  sentence_seq INTEGER, tok_start INTEGER NOT NULL, tok_end INTEGER NOT NULL,
  start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL, confidence REAL NOT NULL,
  status TEXT NOT NULL CHECK(status IN('matched','uncertain','manual')),
  granularity TEXT NOT NULL DEFAULT 'sentence',
  PRIMARY KEY(alignment_id, seq));

CREATE TABLE alignment_gap(
  alignment_id TEXT NOT NULL REFERENCES alignment_run(id), seq INTEGER NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN('skipped_text','audio_only','uncertain')),
  tok_start INTEGER, tok_end INTEGER, start_ms INTEGER, end_ms INTEGER, text TEXT,
  PRIMARY KEY(alignment_id, seq));

CREATE TABLE manual_anchor(
  id TEXT PRIMARY KEY, track_id TEXT NOT NULL REFERENCES audio_track(id),
  extraction_id TEXT NOT NULL, sentence_seq INTEGER NOT NULL, time_ms INTEGER NOT NULL,
  created_at TEXT NOT NULL);

CREATE TABLE reading_anchor(
  id TEXT PRIMARY KEY, version_id TEXT NOT NULL, extraction_id TEXT, track_id TEXT,
  time_ms INTEGER NOT NULL, cue_seq INTEGER, sentence_seq INTEGER, token_seq INTEGER,
  page_index INTEGER, page_label TEXT, selection TEXT, captured_at TEXT NOT NULL);

CREATE TABLE reading_progress(
  track_id TEXT PRIMARY KEY REFERENCES audio_track(id), version_id TEXT NOT NULL,
  anchor_id TEXT REFERENCES reading_anchor(id), time_ms INTEGER NOT NULL,
  playback_rate REAL NOT NULL DEFAULT 1.0, follow INTEGER NOT NULL DEFAULT 1,
  client_seq INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL, last_open TEXT);

CREATE TABLE job(
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, target_id TEXT,
  status TEXT NOT NULL DEFAULT 'queued'
    CHECK(status IN('queued','running','done','failed','cancelled','interrupted')),
  progress INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
  message TEXT, payload TEXT, result TEXT, error TEXT, cancel_requested INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);

-- Explicitly saved sandbox transcripts are files in a separate store; this is only the register.
CREATE TABLE sandbox_export(
  id TEXT PRIMARY KEY, path TEXT NOT NULL, created_at TEXT NOT NULL, user_acknowledged INTEGER NOT NULL);

CREATE TABLE usage_ledger(day TEXT PRIMARY KEY, tokens INTEGER NOT NULL DEFAULT 0);
