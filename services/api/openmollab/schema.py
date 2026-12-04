"""Authoritative, immutable SQLite DDL migrations (schema versions 1 through 13).

Layer 0 foundation module with zero internal package imports so ``storage.py`` never
imports upward into domain modules. Do not modify historical migrations in place;
append new versions monotonically when schema changes are approved.
"""

SCHEMA_VERSION = 17

SEQUENCES_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL, created_at TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1, archived INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sequence_imports(
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
    original_sha256 TEXT NOT NULL, format TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sequences(
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
    batch_id TEXT NOT NULL REFERENCES sequence_imports(id), original_record INTEGER NOT NULL,
    current_revision INTEGER NOT NULL CHECK(current_revision >= 1)
);
CREATE INDEX IF NOT EXISTS seq_project_idx ON sequences(project_id, id);
CREATE TABLE IF NOT EXISTS sequence_revisions(
    sequence_id TEXT NOT NULL REFERENCES sequences(id), revision INTEGER NOT NULL,
    sequence TEXT NOT NULL, sha256 TEXT NOT NULL, length INTEGER NOT NULL,
    name TEXT NOT NULL, topology TEXT NOT NULL, features TEXT NOT NULL, source TEXT NOT NULL,
    warnings TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
    PRIMARY KEY(sequence_id, revision)
);
"""

JOBS_SCHEMA = """
CREATE TABLE jobs(
  id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id), kind TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('queued','running','cancelling','succeeded','failed','cancelled','timed_out','interrupted')),
  payload_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  retry_of TEXT REFERENCES jobs(id), claim TEXT, error_json TEXT, run_id TEXT, report_id TEXT
);
CREATE INDEX jobs_queue ON jobs(state, created_at, id);
CREATE TABLE job_attempts(
  job_id TEXT NOT NULL REFERENCES jobs(id), claim TEXT NOT NULL UNIQUE, started_at TEXT NOT NULL,
  finished_at TEXT, outcome TEXT, PRIMARY KEY(job_id, claim)
);
CREATE TABLE idempotency_records(
  project_key TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, request_sha256 TEXT NOT NULL,
  job_id TEXT NOT NULL REFERENCES jobs(id), PRIMARY KEY(project_key,kind,key)
);
CREATE TABLE analysis_runs(
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), kind TEXT NOT NULL,
  job_id TEXT NOT NULL UNIQUE REFERENCES jobs(id), created_at TEXT NOT NULL,
  input_json TEXT NOT NULL, input_sha256 TEXT NOT NULL, result_json TEXT NOT NULL, software_version TEXT NOT NULL
);
CREATE INDEX runs_project ON analysis_runs(project_id,created_at);
"""

REFERENCES_SCHEMA = """
CREATE TABLE reference_datasets(id TEXT PRIMARY KEY, name TEXT NOT NULL, active_release_id TEXT);
CREATE TABLE reference_releases(
 id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL REFERENCES reference_datasets(id),
 manifest_json TEXT NOT NULL, created_at TEXT NOT NULL, job_id TEXT NOT NULL REFERENCES jobs(id)
);
CREATE INDEX release_dataset_idx ON reference_releases(dataset_id,created_at);
"""

REPORTS_SCHEMA = """
CREATE TABLE primer_entities(
    id TEXT PRIMARY KEY, sequence TEXT NOT NULL UNIQUE
);
CREATE TABLE saved_pairs(
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
    design_run_id TEXT NOT NULL REFERENCES analysis_runs(id), candidate_id TEXT NOT NULL,
    forward_id TEXT NOT NULL REFERENCES primer_entities(id),
    reverse_id TEXT NOT NULL REFERENCES primer_entities(id),
    name TEXT NOT NULL, tags TEXT NOT NULL, revision INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(project_id,design_run_id,candidate_id)
);
CREATE INDEX saved_pairs_project ON saved_pairs(project_id,created_at,id);
CREATE TABLE validations(
    id TEXT PRIMARY KEY, saved_pair_id TEXT NOT NULL REFERENCES saved_pairs(id),
    batch TEXT NOT NULL, method TEXT NOT NULL, observed_date TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('untested','passed','failed','review')),
    notes TEXT NOT NULL, attachments TEXT NOT NULL,
    supersedes_id TEXT UNIQUE REFERENCES validations(id), created_at TEXT NOT NULL
);
CREATE INDEX validations_pair ON validations(saved_pair_id,created_at,id);
CREATE TABLE report_snapshots(
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
    job_id TEXT NOT NULL UNIQUE, saved_pair_id TEXT NOT NULL REFERENCES saved_pairs(id),
    renderer TEXT NOT NULL, files TEXT NOT NULL, created_at TEXT NOT NULL
);
"""

EVIDENCE_RUNS_SCHEMA = """
CREATE TABLE evidence_runs(
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    saved_pair_id TEXT REFERENCES saved_pairs(id),
    kind TEXT NOT NULL CHECK(kind IN ('sanger','qpcr')),
    label TEXT NOT NULL,
    filename TEXT NOT NULL,
    input_media_type TEXT NOT NULL,
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64),
    input_size INTEGER NOT NULL CHECK(input_size>0),
    result_sha256 TEXT NOT NULL CHECK(length(result_sha256)=64),
    result_size INTEGER NOT NULL CHECK(result_size>0),
    provenance_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX evidence_runs_project_time ON evidence_runs(project_id,created_at,id);
CREATE INDEX evidence_runs_pair_time ON evidence_runs(saved_pair_id,created_at,id);
CREATE TRIGGER evidence_runs_immutable_update BEFORE UPDATE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
CREATE TRIGGER evidence_runs_immutable_delete BEFORE DELETE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
"""

EXCHANGE_ARCHIVE_SCHEMA = """
CREATE TABLE imported_reports(
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
    source_sha256 TEXT NOT NULL CHECK(length(source_sha256)=64),
    evidence_links TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX imported_reports_project ON imported_reports(project_id,created_at,id);
"""

LIBRARY_CATALOG_SCHEMA = """
CREATE TABLE library_versions(
    project_id TEXT NOT NULL REFERENCES projects(id),
    key TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version >= 1),
    title TEXT NOT NULL,
    title_search TEXT NOT NULL,
    format TEXT NOT NULL CHECK(format IN ('fasta','genbank')),
    original_sha256 TEXT NOT NULL CHECK(length(original_sha256)=64),
    original_size INTEGER NOT NULL CHECK(original_size > 0),
    record_count INTEGER NOT NULL CHECK(record_count > 0),
    created_at TEXT NOT NULL,
    PRIMARY KEY(project_id,key,version)
);
CREATE TABLE library_records(
    project_id TEXT NOT NULL,
    key TEXT NOT NULL,
    version INTEGER NOT NULL,
    record_number INTEGER NOT NULL CHECK(record_number >= 1),
    metadata_json TEXT NOT NULL,
    annotations_json TEXT NOT NULL,
    search_text TEXT NOT NULL,
    PRIMARY KEY(project_id,key,version,record_number),
    FOREIGN KEY(project_id,key,version) REFERENCES library_versions(project_id,key,version)
);
CREATE TRIGGER library_versions_no_update BEFORE UPDATE ON library_versions
BEGIN SELECT RAISE(ABORT, 'Library versions are immutable'); END;
CREATE TRIGGER library_versions_no_delete BEFORE DELETE ON library_versions
BEGIN SELECT RAISE(ABORT, 'Library versions are immutable'); END;
CREATE TRIGGER library_records_no_update BEFORE UPDATE ON library_records
BEGIN SELECT RAISE(ABORT, 'Library records are immutable'); END;
CREATE TRIGGER library_records_no_delete BEFORE DELETE ON library_records
BEGIN SELECT RAISE(ABORT, 'Library records are immutable'); END;
"""

EVIDENCE_RUNS_V5_MIGRATION = """
DROP TRIGGER IF EXISTS evidence_runs_immutable_update;
DROP TRIGGER IF EXISTS evidence_runs_immutable_delete;
CREATE TABLE evidence_runs_v5(
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    saved_pair_id TEXT REFERENCES saved_pairs(id),
    kind TEXT NOT NULL CHECK(kind IN ('sanger','qpcr','sanger_assembly')),
    label TEXT NOT NULL,
    filename TEXT NOT NULL,
    input_media_type TEXT NOT NULL,
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64),
    input_size INTEGER NOT NULL CHECK(input_size>0),
    result_sha256 TEXT NOT NULL CHECK(length(result_sha256)=64),
    result_size INTEGER NOT NULL CHECK(result_size>0),
    provenance_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
INSERT INTO evidence_runs_v5
    SELECT id,project_id,saved_pair_id,kind,label,filename,input_media_type,
           input_sha256,input_size,result_sha256,result_size,provenance_json,created_at
    FROM evidence_runs;
DROP TABLE evidence_runs;
ALTER TABLE evidence_runs_v5 RENAME TO evidence_runs;
CREATE INDEX evidence_runs_project_time ON evidence_runs(project_id,created_at,id);
CREATE INDEX evidence_runs_pair_time ON evidence_runs(saved_pair_id,created_at,id);
CREATE TRIGGER evidence_runs_immutable_update BEFORE UPDATE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
CREATE TRIGGER evidence_runs_immutable_delete BEFORE DELETE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
"""

CONSTRUCT_LINEAGE_V6_MIGRATION = """
CREATE TABLE construct_lineage(
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    sequence_id TEXT NOT NULL REFERENCES sequences(id),
    sequence_revision INTEGER NOT NULL DEFAULT 1,
    operation TEXT NOT NULL,
    method TEXT NOT NULL,
    parents_json TEXT NOT NULL,
    primers_json TEXT NOT NULL,
    parameters_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX construct_lineage_seq_idx ON construct_lineage(sequence_id, created_at);
CREATE INDEX construct_lineage_proj_idx ON construct_lineage(project_id, created_at);
"""

JOBS_PROGRESS_V7_MIGRATION = """
ALTER TABLE jobs ADD COLUMN progress_percent INTEGER NOT NULL DEFAULT 0;
ALTER TABLE jobs ADD COLUMN stage TEXT NOT NULL DEFAULT '';
"""

EVIDENCE_RUNS_V8_MIGRATION = """
DROP TRIGGER IF EXISTS evidence_runs_immutable_update;
DROP TRIGGER IF EXISTS evidence_runs_immutable_delete;
CREATE TABLE evidence_runs_v8(
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    saved_pair_id TEXT REFERENCES saved_pairs(id),
    kind TEXT NOT NULL CHECK(kind IN ('sanger','qpcr','sanger_assembly','whole_plasmid')),
    label TEXT NOT NULL,
    filename TEXT NOT NULL,
    input_media_type TEXT NOT NULL,
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64),
    input_size INTEGER NOT NULL CHECK(input_size>0),
    result_sha256 TEXT NOT NULL CHECK(length(result_sha256)=64),
    result_size INTEGER NOT NULL CHECK(result_size>0),
    provenance_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
INSERT INTO evidence_runs_v8
    SELECT id,project_id,saved_pair_id,kind,label,filename,input_media_type,
           input_sha256,input_size,result_sha256,result_size,provenance_json,created_at
    FROM evidence_runs;
DROP TABLE evidence_runs;
ALTER TABLE evidence_runs_v8 RENAME TO evidence_runs;
CREATE INDEX evidence_runs_project_time ON evidence_runs(project_id,created_at,id);
CREATE INDEX evidence_runs_pair_time ON evidence_runs(saved_pair_id,created_at,id);
CREATE TRIGGER evidence_runs_immutable_update BEFORE UPDATE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
CREATE TRIGGER evidence_runs_immutable_delete BEFORE DELETE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
"""

EXPERIMENT_PLANS_V9_MIGRATION = """
CREATE TABLE experiment_plans(
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    title TEXT NOT NULL,
    objective TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    source_kind TEXT NOT NULL DEFAULT 'custom',
    created_by TEXT NOT NULL DEFAULT 'user',
    tags_json TEXT NOT NULL DEFAULT '[]',
    plan_json TEXT NOT NULL,
    plan_sha256 TEXT NOT NULL CHECK(length(plan_sha256)=64),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX experiment_plans_project_idx ON experiment_plans(project_id, created_at DESC, id);
"""

EVIDENCE_RUNS_V10_MIGRATION = """
DROP TRIGGER IF EXISTS evidence_runs_immutable_update;
DROP TRIGGER IF EXISTS evidence_runs_immutable_delete;
CREATE TABLE evidence_runs_v10(
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    saved_pair_id TEXT REFERENCES saved_pairs(id),
    kind TEXT NOT NULL CHECK(kind IN ('sanger','qpcr','sanger_assembly','whole_plasmid','elisa')),
    label TEXT NOT NULL,
    filename TEXT NOT NULL,
    input_media_type TEXT NOT NULL,
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64),
    input_size INTEGER NOT NULL CHECK(input_size>0),
    result_sha256 TEXT NOT NULL CHECK(length(result_sha256)=64),
    result_size INTEGER NOT NULL CHECK(result_size>0),
    provenance_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
INSERT INTO evidence_runs_v10
    SELECT id,project_id,saved_pair_id,kind,label,filename,input_media_type,
           input_sha256,input_size,result_sha256,result_size,provenance_json,created_at
    FROM evidence_runs;
DROP TABLE evidence_runs;
ALTER TABLE evidence_runs_v10 RENAME TO evidence_runs;
CREATE INDEX evidence_runs_project_time ON evidence_runs(project_id,created_at,id);
CREATE INDEX evidence_runs_pair_time ON evidence_runs(saved_pair_id,created_at,id);
CREATE TRIGGER evidence_runs_immutable_update BEFORE UPDATE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
CREATE TRIGGER evidence_runs_immutable_delete BEFORE DELETE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
"""

EVIDENCE_RUNS_V11_MIGRATION = """
DROP TRIGGER IF EXISTS evidence_runs_immutable_update;
DROP TRIGGER IF EXISTS evidence_runs_immutable_delete;
CREATE TABLE evidence_runs_v11(
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    saved_pair_id TEXT REFERENCES saved_pairs(id),
    kind TEXT NOT NULL CHECK(kind IN ('sanger','qpcr','sanger_assembly','whole_plasmid','elisa','dpcr','gel')),
    label TEXT NOT NULL,
    filename TEXT NOT NULL,
    input_media_type TEXT NOT NULL,
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64),
    input_size INTEGER NOT NULL CHECK(input_size>0),
    result_sha256 TEXT NOT NULL CHECK(length(result_sha256)=64),
    result_size INTEGER NOT NULL CHECK(result_size>0),
    provenance_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
INSERT INTO evidence_runs_v11
    SELECT id,project_id,saved_pair_id,kind,label,filename,input_media_type,
           input_sha256,input_size,result_sha256,result_size,provenance_json,created_at
    FROM evidence_runs;
DROP TABLE evidence_runs;
ALTER TABLE evidence_runs_v11 RENAME TO evidence_runs;
CREATE INDEX evidence_runs_project_time ON evidence_runs(project_id,created_at,id);
CREATE INDEX evidence_runs_pair_time ON evidence_runs(saved_pair_id,created_at,id);
CREATE TRIGGER evidence_runs_immutable_update BEFORE UPDATE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
CREATE TRIGGER evidence_runs_immutable_delete BEFORE DELETE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
"""

EVIDENCE_RUNS_V12_MIGRATION = """
DROP TRIGGER IF EXISTS evidence_runs_immutable_update;
DROP TRIGGER IF EXISTS evidence_runs_immutable_delete;
CREATE TABLE evidence_runs_v12(
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    saved_pair_id TEXT REFERENCES saved_pairs(id),
    kind TEXT NOT NULL CHECK(kind IN ('sanger','qpcr','sanger_assembly','whole_plasmid','elisa','dpcr','gel','fastq_qc','single_cell_qc')),
    label TEXT NOT NULL,
    filename TEXT NOT NULL,
    input_media_type TEXT NOT NULL,
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64),
    input_size INTEGER NOT NULL CHECK(input_size>0),
    result_sha256 TEXT NOT NULL CHECK(length(result_sha256)=64),
    result_size INTEGER NOT NULL CHECK(result_size>0),
    provenance_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
INSERT INTO evidence_runs_v12
    SELECT id,project_id,saved_pair_id,kind,label,filename,input_media_type,
           input_sha256,input_size,result_sha256,result_size,provenance_json,created_at
    FROM evidence_runs;
DROP TABLE evidence_runs;
ALTER TABLE evidence_runs_v12 RENAME TO evidence_runs;
CREATE INDEX evidence_runs_project_time ON evidence_runs(project_id,created_at,id);
CREATE INDEX evidence_runs_pair_time ON evidence_runs(saved_pair_id,created_at,id);
CREATE TRIGGER evidence_runs_immutable_update BEFORE UPDATE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
CREATE TRIGGER evidence_runs_immutable_delete BEFORE DELETE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
"""

EVIDENCE_RUNS_V13_MIGRATION = """
DROP TRIGGER IF EXISTS evidence_runs_immutable_update;
DROP TRIGGER IF EXISTS evidence_runs_immutable_delete;
CREATE TABLE evidence_runs_v13(
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    saved_pair_id TEXT REFERENCES saved_pairs(id),
    kind TEXT NOT NULL CHECK(kind IN ('sanger','qpcr','sanger_assembly','whole_plasmid','elisa','dpcr','gel','fastq_qc','single_cell_qc','fastq_alignment','single_cell_downstream')),
    label TEXT NOT NULL,
    filename TEXT NOT NULL,
    input_media_type TEXT NOT NULL,
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64),
    input_size INTEGER NOT NULL CHECK(input_size>0),
    result_sha256 TEXT NOT NULL CHECK(length(result_sha256)=64),
    result_size INTEGER NOT NULL CHECK(result_size>0),
    provenance_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
INSERT INTO evidence_runs_v13
    SELECT id,project_id,saved_pair_id,kind,label,filename,input_media_type,
           input_sha256,input_size,result_sha256,result_size,provenance_json,created_at
    FROM evidence_runs;
DROP TABLE evidence_runs;
ALTER TABLE evidence_runs_v13 RENAME TO evidence_runs;
CREATE INDEX evidence_runs_project_time ON evidence_runs(project_id,created_at,id);
CREATE INDEX evidence_runs_pair_time ON evidence_runs(saved_pair_id,created_at,id);
CREATE TRIGGER evidence_runs_immutable_update BEFORE UPDATE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
CREATE TRIGGER evidence_runs_immutable_delete BEFORE DELETE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
"""

EVIDENCE_RUNS_V14_MIGRATION = """
DROP TRIGGER IF EXISTS evidence_runs_immutable_update;
DROP TRIGGER IF EXISTS evidence_runs_immutable_delete;
CREATE TABLE evidence_runs_v14(
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    saved_pair_id TEXT REFERENCES saved_pairs(id),
    kind TEXT NOT NULL CHECK(kind IN ('sanger','qpcr','sanger_assembly','whole_plasmid','elisa','dpcr','gel','fastq_qc','single_cell_qc','fastq_alignment','single_cell_downstream','rna_seq','single_cell_expression')),
    label TEXT NOT NULL,
    filename TEXT NOT NULL,
    input_media_type TEXT NOT NULL,
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64),
    input_size INTEGER NOT NULL CHECK(input_size>0),
    result_sha256 TEXT NOT NULL CHECK(length(result_sha256)=64),
    result_size INTEGER NOT NULL CHECK(result_size>0),
    provenance_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
INSERT INTO evidence_runs_v14
    SELECT id,project_id,saved_pair_id,kind,label,filename,input_media_type,
           input_sha256,input_size,result_sha256,result_size,provenance_json,created_at
    FROM evidence_runs;
DROP TABLE evidence_runs;
ALTER TABLE evidence_runs_v14 RENAME TO evidence_runs;
CREATE INDEX evidence_runs_project_time ON evidence_runs(project_id,created_at,id);
CREATE INDEX evidence_runs_pair_time ON evidence_runs(saved_pair_id,created_at,id);
CREATE TRIGGER evidence_runs_immutable_update BEFORE UPDATE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
CREATE TRIGGER evidence_runs_immutable_delete BEFORE DELETE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
"""

EVIDENCE_RUNS_V15_MIGRATION = """
DROP TRIGGER IF EXISTS evidence_runs_immutable_update;
DROP TRIGGER IF EXISTS evidence_runs_immutable_delete;
CREATE TABLE evidence_runs_v15(
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    saved_pair_id TEXT REFERENCES saved_pairs(id),
    kind TEXT NOT NULL CHECK(kind IN ('sanger','qpcr','sanger_assembly','whole_plasmid','elisa','dpcr','gel','fastq_qc','single_cell_qc','fastq_alignment','single_cell_downstream','rna_seq','single_cell_expression','single_cell_umi')),
    label TEXT NOT NULL,
    filename TEXT NOT NULL,
    input_media_type TEXT NOT NULL,
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64),
    input_size INTEGER NOT NULL CHECK(input_size>0),
    result_sha256 TEXT NOT NULL CHECK(length(result_sha256)=64),
    result_size INTEGER NOT NULL CHECK(result_size>0),
    provenance_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
INSERT INTO evidence_runs_v15
    SELECT id,project_id,saved_pair_id,kind,label,filename,input_media_type,
           input_sha256,input_size,result_sha256,result_size,provenance_json,created_at
    FROM evidence_runs;
DROP TABLE evidence_runs;
ALTER TABLE evidence_runs_v15 RENAME TO evidence_runs;
CREATE INDEX evidence_runs_project_time ON evidence_runs(project_id,created_at,id);
CREATE INDEX evidence_runs_pair_time ON evidence_runs(saved_pair_id,created_at,id);
CREATE TRIGGER evidence_runs_immutable_update BEFORE UPDATE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
CREATE TRIGGER evidence_runs_immutable_delete BEFORE DELETE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
"""

EVIDENCE_RUNS_V16_MIGRATION = """
DROP TRIGGER IF EXISTS evidence_runs_immutable_update;
DROP TRIGGER IF EXISTS evidence_runs_immutable_delete;
CREATE TABLE evidence_runs_v16(
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    saved_pair_id TEXT REFERENCES saved_pairs(id),
    kind TEXT NOT NULL CHECK(kind IN ('sanger','qpcr','sanger_assembly','whole_plasmid','elisa','dpcr','gel','fastq_qc','single_cell_qc','fastq_alignment','single_cell_downstream','rna_seq','single_cell_expression','single_cell_umi','rna_transcript_quant','rna_count_merge')),
    label TEXT NOT NULL,
    filename TEXT NOT NULL,
    input_media_type TEXT NOT NULL,
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64),
    input_size INTEGER NOT NULL CHECK(input_size>0),
    result_sha256 TEXT NOT NULL CHECK(length(result_sha256)=64),
    result_size INTEGER NOT NULL CHECK(result_size>0),
    provenance_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
INSERT INTO evidence_runs_v16
    SELECT id,project_id,saved_pair_id,kind,label,filename,input_media_type,
           input_sha256,input_size,result_sha256,result_size,provenance_json,created_at
    FROM evidence_runs;
DROP TABLE evidence_runs;
ALTER TABLE evidence_runs_v16 RENAME TO evidence_runs;
CREATE INDEX evidence_runs_project_time ON evidence_runs(project_id,created_at,id);
CREATE INDEX evidence_runs_pair_time ON evidence_runs(saved_pair_id,created_at,id);
CREATE TRIGGER evidence_runs_immutable_update BEFORE UPDATE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
CREATE TRIGGER evidence_runs_immutable_delete BEFORE DELETE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
"""

EVIDENCE_RUNS_V17_MIGRATION = """
DROP TRIGGER IF EXISTS evidence_runs_immutable_update;
DROP TRIGGER IF EXISTS evidence_runs_immutable_delete;
CREATE TABLE evidence_runs_v17(
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    saved_pair_id TEXT REFERENCES saved_pairs(id),
    kind TEXT NOT NULL CHECK(kind IN ('sanger','qpcr','sanger_assembly','whole_plasmid','elisa','dpcr','gel','fastq_qc','single_cell_qc','fastq_alignment','single_cell_downstream','rna_seq','single_cell_expression','single_cell_umi','rna_transcript_quant','rna_count_merge','bulk_rna_de')),
    label TEXT NOT NULL,
    filename TEXT NOT NULL,
    input_media_type TEXT NOT NULL,
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64),
    input_size INTEGER NOT NULL CHECK(input_size>0),
    result_sha256 TEXT NOT NULL CHECK(length(result_sha256)=64),
    result_size INTEGER NOT NULL CHECK(result_size>0),
    provenance_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
INSERT INTO evidence_runs_v17
    SELECT id,project_id,saved_pair_id,kind,label,filename,input_media_type,
           input_sha256,input_size,result_sha256,result_size,provenance_json,created_at
    FROM evidence_runs;
DROP TABLE evidence_runs;
ALTER TABLE evidence_runs_v17 RENAME TO evidence_runs;
CREATE INDEX evidence_runs_project_time ON evidence_runs(project_id,created_at,id);
CREATE INDEX evidence_runs_pair_time ON evidence_runs(saved_pair_id,created_at,id);
CREATE TRIGGER evidence_runs_immutable_update BEFORE UPDATE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
CREATE TRIGGER evidence_runs_immutable_delete BEFORE DELETE ON evidence_runs BEGIN
    SELECT RAISE(ABORT, 'Experiment evidence is immutable');
END;
"""

MIGRATIONS = (
    (
        "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);\n"
        f"{SEQUENCES_SCHEMA}\n{JOBS_SCHEMA}\n{REFERENCES_SCHEMA}\n{REPORTS_SCHEMA}"
    ),
    EVIDENCE_RUNS_SCHEMA,
    EXCHANGE_ARCHIVE_SCHEMA,
    LIBRARY_CATALOG_SCHEMA,
    EVIDENCE_RUNS_V5_MIGRATION,
    CONSTRUCT_LINEAGE_V6_MIGRATION,
    JOBS_PROGRESS_V7_MIGRATION,
    EVIDENCE_RUNS_V8_MIGRATION,
    EXPERIMENT_PLANS_V9_MIGRATION,
    EVIDENCE_RUNS_V10_MIGRATION,
    EVIDENCE_RUNS_V11_MIGRATION,
    EVIDENCE_RUNS_V12_MIGRATION,
    EVIDENCE_RUNS_V13_MIGRATION,
    EVIDENCE_RUNS_V14_MIGRATION,
    EVIDENCE_RUNS_V15_MIGRATION,
    EVIDENCE_RUNS_V16_MIGRATION,
    EVIDENCE_RUNS_V17_MIGRATION,
)
