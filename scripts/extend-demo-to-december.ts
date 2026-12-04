import { eq, sql } from "drizzle-orm";
import { getDb } from "../src/db";
import {
  plants,
  plantCapacities,
  productionPlans,
  dailyOutputs,
  batches,
  salesCommitments,
} from "../src/db/schema";
import { addDays, PROVISIONAL_LEAD_TIME_DAYS } from "../src/lib/import-helpers";

// Extends the existing Aug/Sep 2026 demo dataset through December 2026,
// reusing the exact same monthly capacity/plan figures and the same
// attainment bands already in the DB (rescale-to-realistic-units.ts,
// rename-to-real-plants.ts) so the numbers stay consistent -- only the
// date range grows. October is "today" (2026-10-09) and gets a realistic
// in-progress mix; November/December are fully future, so their batches
// are all "planned".
const db = getDb();

const STREAMS = ["cation", "anion", "mixed_bed"] as const;
type Stream = (typeof STREAMS)[number];

const PLANT_DEFS = [
  { code: "DMP1", batchPrefix: "DMP1", band: [0.75, 0.85] as [number, number] },
  { code: "JHA1", batchPrefix: "PNQ1", band: [0.75, 0.85] as [number, number] },
  { code: "PAU1", batchPrefix: "PAU1", band: [0.85, 1.05] as [number, number] },
];

const MONTHLY_CAPACITY: Record<string, Record<Stream, number>> = {
  DMP1: { cation: 520, anion: 430, mixed_bed: 250 },
  JHA1: { cation: 345, anion: 290, mixed_bed: 165 },
  PAU1: { cation: 215, anion: 180, mixed_bed: 105 },
};

const MONTHLY_PLAN: Record<string, Record<Stream, number>> = {
  DMP1: { cation: 440, anion: 365, mixed_bed: 210 },
  JHA1: { cation: 293, anion: 246, mixed_bed: 140 },
  PAU1: { cation: 181, anion: 151, mixed_bed: 88 },
};

const PRODUCT: Record<Stream, { sub: string; code: string }> = {
  cation: { sub: "Standard Grade", code: "C-100" },
  anion: { sub: "Standard Grade", code: "A-200" },
  mixed_bed: { sub: "Standard Grade", code: "MB-300" },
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

  const MONTHS = [10, 11, 12];

  // --- Capacity + production plan ---
  for (const monthNum of MONTHS) {
    const monthStart = dateStr(2026, monthNum, 1);
    for (const p of PLANT_DEFS) {
      for (const stream of STREAMS) {
        const capacity = MONTHLY_CAPACITY[p.code][stream];
        const plan = MONTHLY_PLAN[p.code][stream];
        const { sub, code } = PRODUCT[stream];

        await db.insert(plantCapacities).values({
          plantId: plantIds[p.code],
          stream,
          subProduct: sub,
          product: code,
          monthlyCapacityQty: String(capacity),
          effectiveMonth: monthStart,
        });

        await db
          .insert(productionPlans)
          .values({ plantId: plantIds[p.code], stream, planMonth: monthStart, plannedQty: String(plan) })
          .onConflictDoUpdate({
            target: [productionPlans.plantId, productionPlans.stream, productionPlans.planMonth],
            set: { plannedQty: String(plan) },
          });
      }
    }
  }
  console.log("Capacity + production plans inserted for Oct/Nov/Dec.");

  // --- Daily output: same attainment band per plant as Aug/Sep ---
  for (const monthNum of MONTHS) {
    const numDays = daysInMonth(2026, monthNum);
    for (const p of PLANT_DEFS) {
      for (const stream of STREAMS) {
        const plan = MONTHLY_PLAN[p.code][stream];
        const dailyTarget = plan / numDays;
        const [lo, hi] = p.band;
        for (let day = 1; day <= numDays; day++) {
          const actual = Math.round(dailyTarget * rand(lo, hi) * 10) / 10;
          await db
            .insert(dailyOutputs)
            .values({
              plantId: plantIds[p.code],
              stream,
              outputDate: dateStr(2026, monthNum, day),
              actualQty: String(actual),
            })
            .onConflictDoNothing();
        }
      }
    }
  }
  console.log("Daily output inserted for Oct/Nov/Dec.");

  // --- Batches ---
  const batchQty = () => String(Math.round(rand(150, 400)));

  for (const p of PLANT_DEFS) {
    for (const stream of STREAMS) {
      const tag = streamTag(stream);
      let seq = await nextSeq(p.batchPrefix, tag);
      const bn = () => `${p.batchPrefix}-${tag}-${String(seq++).padStart(4, "0")}`;

      // October — "today" is the 9th, so days 6/7 are already in the past.
      await db.insert(batches).values({
        batchNumber: bn(),
        plantId: plantIds[p.code],
        stream,
        plannedQty: batchQty(),
        actualQty: batchQty(),
        plannedCompletion: dateStr(2026, 10, 6),
        actualCompletion: dateStr(2026, 10, 6),
        status: "completed",
      });
      await db.insert(batches).values({
        batchNumber: bn(),
        plantId: plantIds[p.code],
        stream,
        plannedQty: batchQty(),
        actualQty: null,
        plannedCompletion: dateStr(2026, 10, 7),
        actualCompletion: null,
        status: "delayed",
      });
      await db.insert(batches).values({
        batchNumber: bn(),
        plantId: plantIds[p.code],
        stream,
        plannedQty: batchQty(),
        actualQty: null,
        plannedCompletion: dateStr(2026, 10, 14),
        actualCompletion: null,
        status: "planned",
      });
      await db.insert(batches).values({
        batchNumber: bn(),
        plantId: plantIds[p.code],
        stream,
        plannedQty: batchQty(),
        actualQty: null,
        plannedCompletion: dateStr(2026, 10, 24),
        actualCompletion: null,
        status: "planned",
      });

      // November + December — fully future, so everything is still "planned".
      for (const monthNum of [11, 12]) {
        for (const day of [4, 10, 18, 26]) {
          await db.insert(batches).values({
            batchNumber: bn(),
            plantId: plantIds[p.code],
            stream,
            plannedQty: batchQty(),
            actualQty: null,
            plannedCompletion: dateStr(2026, monthNum, day),
            actualCompletion: null,
            status: "planned",
          });
        }
      }
    }
  }
  console.log("Batches inserted for Oct/Nov/Dec.");

  // --- Sales commitments: same realistic scale as the rest of the dataset ---
  const existingCount = await db.select({ count: sql<string>`count(*)` }).from(salesCommitments);
  let i = Number(existingCount[0].count);
  const startSeq = i;
  const monthForIndex = (idx: number) => [10, 11, 12][idx % 3];

  for (let n = 0; n < 15; n++) {
    const plant = PLANT_DEFS[i % PLANT_DEFS.length];
    const item = ITEMS[i % ITEMS.length];
    const customer = CUSTOMERS[i % CUSTOMERS.length];
    const month = monthForIndex(n);
    const day = 3 + (i % 26);
    const qty = Math.round(rand(3000, 25000));
    const value = qty * Math.round(rand(200, 310));
    const pallets = Math.max(1, Math.round(qty / 1132));
    const orderDate = dateStr(2026, month, day);

    await db.insert(salesCommitments).values({
      salesOrderNumber: `SO-2026-${String(1000 + i)}`,
      salesOrderDate: orderDate,
      requiredDate: addDays(orderDate, PROVISIONAL_LEAD_TIME_DAYS),
      salespersonName: ["R. Kulkarni", "S. Mehta", "A. Iyer"][i % 3],
      customerName: customer,
      dispatchLocation: plant.code,
      itemCode: item.code,
      itemDescription: item.desc,
      balanceQty: String(qty),
      palletsRequired: String(pallets),
      balanceValue: String(value),
      subPu: `SUBPU-${(i % 4) + 1}`,
      productSubgroup: "Ion Exchange Resin",
      businessGroup: item.group,
      mfgPlantId: plantIds[plant.code],
    });
    i++;
  }
  console.log(`Sales commitments inserted: SO-2026-${1000 + startSeq} .. SO-2026-${1000 + i - 1}`);

  console.log("Done — demo data now runs through December 2026.");
}

main().then(() => process.exit(0));
