-- Resin Ops database schema (Postgres / Neon). This is the same schema the
-- Next.js backend managed with Drizzle; the live database already has it, so
-- this file is only needed to create a fresh database:
--   psql "$DATABASE_URL" -f db/schema.sql
-- Safe to re-run: everything is created only if missing.

do $$ begin
  create type stream as enum ('cation', 'anion', 'mixed_bed');
exception when duplicate_object then null; end $$;

do $$ begin
  create type batch_status as enum ('planned', 'in_progress', 'completed', 'delayed');
exception when duplicate_object then null; end $$;

do $$ begin
  create type file_import_type as enum ('sales_commitment', 'plant_capacity', 'daily_output', 'planning_capacity_master');
exception when duplicate_object then null; end $$;

-- Plants — e.g. DMP1 (Dahej). Source of truth for which plants exist.
create table if not exists plants (
  id uuid primary key default gen_random_uuid(),
  code text not null,
  name text not null,
  created_at timestamptz not null default now()
);
create unique index if not exists plants_code_idx on plants (code);

-- Tracks each file import (Phase 1 is file-import based — no direct ERP integration).
create table if not exists file_imports (
  id uuid primary key default gen_random_uuid(),
  file_type file_import_type not null,
  file_name text not null,
  uploaded_by text,
  row_count integer,
  created_at timestamptz not null default now()
);

-- Plant Capacity Master File: Sub Product -> Stream -> Product, by plant.
-- Anchor/source-of-truth for what can be produced, where, and how much.
create table if not exists plant_capacities (
  id uuid primary key default gen_random_uuid(),
  plant_id uuid not null constraint plant_capacities_plant_id_plants_id_fk references plants (id) on delete cascade,
  stream stream not null,
  sub_product text not null,
  product text not null,
  monthly_capacity_qty numeric(14, 2) not null,
  effective_month date not null,
  import_id uuid constraint plant_capacities_import_id_file_imports_id_fk references file_imports (id) on delete set null,
  created_at timestamptz not null default now()
);

-- Sales Commitment Data (Next Month) — demand-side input driving the plan.
create table if not exists sales_commitments (
  id uuid primary key default gen_random_uuid(),
  sales_order_number text not null,
  sales_order_date date not null,
  -- From the file if present, else backfilled as sales_order_date + a provisional lead time.
  required_date date,
  salesperson_name text,
  customer_name text not null,
  dispatch_location text,
  item_code text not null,
  item_description text,
  balance_qty numeric(14, 2) not null,
  pallets_required numeric(12, 2),
  balance_value numeric(16, 2),
  sub_pu text,
  product_subgroup text,
  business_group text,
  mfg_plant_id uuid constraint sales_commitments_mfg_plant_id_plants_id_fk references plants (id) on delete set null,
  import_id uuid constraint sales_commitments_import_id_file_imports_id_fk references file_imports (id) on delete set null,
  created_at timestamptz not null default now()
);

-- Stream-wise Monthly Production Plan, per plant, derived from capacity + commitments.
create table if not exists production_plans (
  id uuid primary key default gen_random_uuid(),
  plant_id uuid not null constraint production_plans_plant_id_plants_id_fk references plants (id) on delete cascade,
  stream stream not null,
  plan_month date not null,
  planned_qty numeric(14, 2) not null,
  created_at timestamptz not null default now()
);
create unique index if not exists production_plans_plant_stream_month_idx
  on production_plans (plant_id, stream, plan_month);

-- Batch schedule — atomic unit of production scheduling.
create table if not exists batches (
  id uuid primary key default gen_random_uuid(),
  batch_number text not null,
  plant_id uuid not null constraint batches_plant_id_plants_id_fk references plants (id) on delete cascade,
  stream stream not null,
  planned_qty numeric(14, 2) not null,
  actual_qty numeric(14, 2),
  planned_completion date not null,
  actual_completion date,
  status batch_status not null default 'planned',
  created_at timestamptz not null default now()
);

-- Daily output tracking — actuals per plant/stream/day.
create table if not exists daily_outputs (
  id uuid primary key default gen_random_uuid(),
  plant_id uuid not null constraint daily_outputs_plant_id_plants_id_fk references plants (id) on delete cascade,
  stream stream not null,
  output_date date not null,
  actual_qty numeric(14, 2) not null,
  import_id uuid constraint daily_outputs_import_id_file_imports_id_fk references file_imports (id) on delete set null,
  created_at timestamptz not null default now()
);
create unique index if not exists daily_outputs_plant_stream_date_idx
  on daily_outputs (plant_id, stream, output_date);
