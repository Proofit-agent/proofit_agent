-- The ingestion worker connects directly to PostgreSQL. Keep its state outside the Data API.
create schema if not exists proofit_private;
revoke all on schema proofit_private from public;

create table proofit_private.greenhouse_postings (
    posting_id text primary key,
    source_url text not null,
    source_updated_at timestamptz,
    fingerprint text not null,
    posting_json jsonb not null
);

alter table proofit_private.greenhouse_postings enable row level security;
