-- Personal research corpus schema v1. User-authored content only (BND-01/02, NOTE-01).
-- The CHECK constraints make a non-user author unrepresentable.
CREATE TABLE note_anchor(
  id TEXT PRIMARY KEY, version_id TEXT, version_sha256 TEXT, extraction_id TEXT, track_id TEXT,
  time_ms INTEGER, sentence_seq INTEGER, tok_start INTEGER, tok_end INTEGER,
  page_index INTEGER, page_label TEXT, passage_text TEXT,
  -- citation snapshot so the note stays citable if the source goes missing (§10.3)
  cite_title TEXT, cite_authors TEXT, cite_year TEXT, cite_edition TEXT, captured_at TEXT NOT NULL);

CREATE TABLE note(
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  authorship TEXT NOT NULL DEFAULT 'user' CHECK(authorship = 'user'),
  provenance TEXT NOT NULL CHECK(provenance IN('own_observation','source_quotation','external_ai_excerpt')),
  input_kind TEXT NOT NULL CHECK(input_kind IN('typed','dictation')),
  status TEXT NOT NULL CHECK(status IN('draft','confirmed','revised','deleted')),
  original_text TEXT NOT NULL,          -- raw transcript / first typed text; never rewritten
  quotation TEXT,                       -- kept separate from the user's observation
  audio_path TEXT,                      -- opt-in original voice recording
  anchor_id TEXT REFERENCES note_anchor(id),
  current_revision_id TEXT);

CREATE TABLE note_revision(
  id TEXT PRIMARY KEY, note_id TEXT NOT NULL REFERENCES note(id),
  parent_id TEXT REFERENCES note_revision(id), text TEXT NOT NULL,
  change_type TEXT NOT NULL CHECK(change_type IN('original','draft_autosave','confirm','edit','delete','restore')),
  editor TEXT NOT NULL DEFAULT 'user' CHECK(editor = 'user'), created_at TEXT NOT NULL);

CREATE TABLE note_tag(note_id TEXT NOT NULL REFERENCES note(id), tag TEXT NOT NULL, PRIMARY KEY(note_id, tag));

CREATE TABLE note_citation(
  note_id TEXT NOT NULL REFERENCES note(id), evidence_id TEXT NOT NULL,
  excerpt TEXT, page_label TEXT, page_index INTEGER, PRIMARY KEY(note_id, evidence_id));
