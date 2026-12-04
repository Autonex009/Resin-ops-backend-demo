import { eq, gte, sql } from "drizzle-orm";
import { getDb } from "../src/db";
import { plants, dailyOutputs, batches, salesCommitments } from "../src/db/schema";
import { addDays, PROVISIONAL_LEAD_TIME_DAYS } from "../src/lib/import-helpers";

// Finishes what extend-demo-to-december.ts started -- that run was cut off
// partway through October's daily output, after Oct/Nov/Dec capacity and
// plans were already in. Same figures and attainment bands, but "today" is
// now 2026-12-04: daily output runs through Dec 3, Oct/Nov batches are done
// (a few late), and only December's batches are still open. Safe to re-run:
// daily output skips existing days, batches/commitments skip if already there.
const db = getDb();

const TODAY = "2026-12-04";

const STREAMS = ["cation", "anion", "mixed_bed"] as const;
type Stream = (typeof STREAMS)[number];

const PLANT_DEFS = [
  { code: "DMP1", batchPrefix: "DMP1", band: [0.75, 0.85] as [number, number] },
  { code: "JHA1", batchPrefix: "PNQ1", band: [0.75, 0.85] as [number, number] },
  { code: "PAU1", batchPrefix: "PAU1", band: [0.85, 1.05] as [number, number] },
];

const MONTHLY_PLAN: Record<string, Record<Stream, number>> = {
  DMP1: { cation: 440, anion: 365, mixed_bed: 210 },
  JHA1: { cation: 293, anion: 246, mixed_bed: 140 },
  PAU1: { cation: 181, anion: 151, mixed_bed: 88 },
};

const CUSTOMERS = [
  "Apex Chemicals Pvt Ltd",
  "Kaveri Industries",
  "Bharat Water Solutions",
  "Sundar Power Projects",
  "Nilgiri Textiles",
  "Vishwas Pharma",
  "Ganga Steel Works",
  "Coastal Desalination Co.",
];

const ITEMS = [
  { code: "C-100", desc: "Cation Exchange Resin - Standard Grade", group: "Industrial" },
  { code: "A-200", desc: "Anion Exchange Resin - Standard Grade", group: "Municipal" },
  { code: "MB-300", desc: "Mixed Bed Resin - Standard Grade", group: "Power" },
  { code: "C-150", desc: "Cation Exchange Resin - Premium Grade", group: "Pharma" },
];

function rand(min: number, max: number) {
  return Math.random() * (max - min) + min;
}

function dateStr(year: number, month: number, day: number) {
  return `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

function daysInMonth(year: number, month: number) {
  return new Date(Date.UTC(year, month, 0)).getUTCDate();
}

function streamTag(stream: Stream) {
  return stream === "mixed_bed" ? "MB" : stream.slice(0, 3).toUpperCase();
}

async function nextSeq(prefix: string, tag: string) {
  const rows = await db.query.batches.findMany({ where: sql`${batches.batchNumber} like ${`${prefix}-${tag}-%`}` });
  let max = 0;
  for (const r of rows) {
    const n = parseInt(r.batchNumber.split("-").pop() || "0", 10);
    if (n > max) max = n;
  }
  return max + 1;
}

async function main() {
  const plantIds: Record<string, string> = {};
  for (const p of PLANT_DEFS) {
    const row = await db.query.plants.findFirst({ where: eq(plants.code, p.code) });
    if (!row) throw new Error(`Plant ${p.code} not found`);
    plantIds[p.code] = row.id;
  }

  // --- September batches left planned/in_progress by the original seed: close them out ---
  const staleBatches = await db.query.batches.findMany({
    where: sql`${batches.plannedCompletion} < '2026-10-01' and ${batches.status} <> 'completed'`,
    with: { plant: true },
  });
  for (const b of staleBatches) {
    const [lo, hi] = PLANT_DEFS.find((p) => p.code === b.plant.code)!.band;
    await db
      .update(batches)
      .set({
        actualQty: String(Math.round(Number(b.plannedQty) * rand(lo, hi))),
        actualCompletion: addDays(b.plannedCompletion, b.plant.code !== "PAU1" && Math.random() < 0.3 ? 1 : 0),
        status: "completed",
      })
      .where(eq(batches.id, b.id));
  }
  console.log(`September batches: ${staleBatches.length} marked completed.`);

  // --- Daily output: Oct 1 .. Dec 31 (full months, like Aug/Sep), filling only missing days ---
  const outputRows: (typeof dailyOutputs.$inferInsert)[] = [];
  for (const monthNum of [10, 11, 12]) {
    const numDays = daysInMonth(2026, monthNum);
    for (const p of PLANT_DEFS) {
      for (const stream of STREAMS) {
        const dailyTarget = MONTHLY_PLAN[p.code][stream] / numDays;
        const [lo, hi] = p.band;
        for (let day = 1; day <= numDays; day++) {
          const outputDate = dateStr(2026, monthNum, day);
          outputRows.push({
            plantId: plantIds[p.code],
            stream,
            outputDate,
            actualQty: String(Math.round(dailyTarget * rand(lo, hi) * 10) / 10),
          });
        }
      }
    }
  }
  const insertedOutputs = await db.insert(dailyOutputs).values(outputRows).onConflictDoNothing().returning({ id: dailyOutputs.id });
  console.log(`Daily output: ${insertedOutputs.length} missing rows inserted (Oct 1 .. Dec 31).`);

  // --- Batches: Oct 6/7/14/24, Nov + Dec 4/10/18/26 ---
  const existingBatches = await db.select({ count: sql<string>`count(*)` }).from(batches).where(gte(batches.plannedCompletion, "2026-10-01"));
  if (Number(existingBatches[0].count) > 0) {
    console.log("Batches: Oct-Dec batches already present, skipping.");
  } else {
    const batchRows: (typeof batches.$inferInsert)[] = [];
    for (const p of PLANT_DEFS) {
      for (const stream of STREAMS) {
        const tag = streamTag(stream);
        let seq = await nextSeq(p.batchPrefix, tag);
        const [lo, hi] = p.band;
        const days = [
          dateStr(2026, 10, 6), dateStr(2026, 10, 7), dateStr(2026, 10, 14), dateStr(2026, 10, 24),
          ...[11, 12].flatMap((m) => [4, 10, 18, 26].map((d) => dateStr(2026, m, d))),
        ];
        for (const plannedCompletion of days) {
          const plannedQty = Math.round(rand(150, 400));
          const base = { batchNumber: `${p.batchPrefix}-${tag}-${String(seq++).padStart(4, "0")}`, plantId: plantIds[p.code], stream, plannedQty: String(plannedQty), plannedCompletion };

          if (plannedCompletion === dateStr(2026, 11, 26) && p.code !== "PAU1") {
            // Most recent past batch at the under-attaining plants is still running late.
            batchRows.push({ ...base, status: "delayed" });
          } else if (plannedCompletion < TODAY) {
            // Done; the slower plants occasionally finish a day or two late.
            const slip = p.code !== "PAU1" && Math.random() < 0.3 ? Math.ceil(rand(1, 2)) : 0;
            batchRows.push({
              ...base,
              actualQty: String(Math.round(plannedQty * rand(lo, hi))),
              actualCompletion: addDays(plannedCompletion, slip),
              status: "completed",
            });
          } else if (plannedCompletion === TODAY) {
            batchRows.push({ ...base, status: "in_progress" });
          } else {
            batchRows.push({ ...base, status: "planned" });
          }
        }
      }
    }
    await db.insert(batches).values(batchRows);
    console.log(`Batches: ${batchRows.length} inserted for Oct/Nov/Dec.`);
  }

  // --- Sales commitments: 5 per month for Oct/Nov/Dec ---
  const existingCommitments = await db
    .select({ count: sql<string>`count(*)` })
    .from(salesCommitments)
    .where(gte(salesCommitments.salesOrderDate, "2026-10-01"));
  if (Number(existingCommitments[0].count) > 0) {
    console.log("Sales commitments: Oct-Dec commitments already present, skipping.");
  } else {
    const allCount = await db.select({ count: sql<string>`count(*)` }).from(salesCommitments);
    let i = Number(allCount[0].count);
    const startSeq = i;
    const commitmentRows: (typeof salesCommitments.$inferInsert)[] = [];
    for (let n = 0; n < 15; n++) {
      const plant = PLANT_DEFS[i % PLANT_DEFS.length];
      const item = ITEMS[i % ITEMS.length];
      const month = [10, 11, 12][Math.floor(n / 5)];
      // December orders only up to today; earlier months spread across the month.
      const day = month === 12 ? [1, 1, 2, 3, 3][n % 5] : [3, 8, 13, 18, 23][n % 5];
      const qty = Math.round(rand(3000, 25000));
      const orderDate = dateStr(2026, month, day);
      commitmentRows.push({
        salesOrderNumber: `SO-2026-${String(1000 + i)}`,
        salesOrderDate: orderDate,
        requiredDate: addDays(orderDate, PROVISIONAL_LEAD_TIME_DAYS),
        salespersonName: ["R. Kulkarni", "S. Mehta", "A. Iyer"][i % 3],
        customerName: CUSTOMERS[i % CUSTOMERS.length],
        dispatchLocation: plant.code,
        itemCode: item.code,
        itemDescription: item.desc,
        balanceQty: String(qty),
        palletsRequired: String(Math.max(1, Math.round(qty / 1132))),
        balanceValue: String(qty * Math.round(rand(200, 310))),
        subPu: `SUBPU-${(i % 4) + 1}`,
        productSubgroup: "Ion Exchange Resin",
        businessGroup: item.group,
        mfgPlantId: plantIds[plant.code],
      });
      i++;
    }
    await db.insert(salesCommitments).values(commitmentRows);
    console.log(`Sales commitments inserted: SO-2026-${1000 + startSeq} .. SO-2026-${1000 + i - 1}`);
  }

  console.log("Done — demo data now complete through December 2026.");
}

main().then(() => process.exit(0));
