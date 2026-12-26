export interface Env {
  DB: D1Database;
  INGEST_SECRET: string;
}

interface IngestHorse {
  number: string;
  gate?: number | null;
  name: string;
  weight_kg?: number | null;
  rating?: number | null;
  form_string?: string | null;
  recent_digits?: number[];
  days_since_last?: number | null;
  best_time_sec?: number | null;
  s20_score?: number | null;
  jockey?: string;
  trainer?: string;
  owner?: string;
  odds?: number | null;
  pct?: number | null;
}

interface IngestPayload {
  race_id: string;
  race_date: string;
  track: string;
  race_number: number;
  title: string;
  distance_m?: number | null;
  surface?: string;
  start_time?: string;
  source: string;
  horses: IngestHorse[];
}

// منابعی که «کارت کامل کورس» می‌فرستند؛ اسبی که در ارسال بعدی این منابع نباشد، خط‌خورده حساب می‌شود
const CARD_SOURCES = new Set(["tjk", "asbdavani"]);
const SNAPSHOT_RETENTION_DAYS = 90;

function todayInTehran(): string {
  // تاریخ امروز به وقت ایران (UTC+03:30) به‌جای UTC
  return new Date(Date.now() + 210 * 60 * 1000).toISOString().slice(0, 10);
}

function safeJsonArray(raw: unknown): number[] {
  try {
    const v = JSON.parse(String(raw ?? "[]"));
    return Array.isArray(v) ? v : [];
  } catch {
    return [];
  }
}

function validatePayload(p: any): string | null {
  if (!p || typeof p !== "object") return "payload must be an object";
  if (typeof p.race_id !== "string" || !p.race_id.trim()) return "race_id is required";
  if (typeof p.race_date !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(p.race_date)) return "race_date must be YYYY-MM-DD";
  if (typeof p.track !== "string") return "track is required";
  if (!Number.isInteger(p.race_number)) return "race_number must be an integer";
  if (typeof p.source !== "string" || !p.source.trim()) return "source is required";
  if (!Array.isArray(p.horses)) return "horses must be an array";
  if (p.horses.length > 40) return "too many horses";
  for (const h of p.horses) {
    if (!h || typeof h.name !== "string" || typeof h.number !== "string") return "each horse needs name and number (string)";
  }
  return null;
}

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, Authorization",
};

function normalizeHorseName(name: string): string {
  return (name || "")
    .replace(/\([^)]*\)/g, "")
    .replace(/İ/g, "i")
    .replace(/I/g, "i")
    .replace(/ı/g, "i")
    .replace(/[Şş]/g, "s")
    .replace(/[Ğğ]/g, "g")
    .replace(/[Üü]/g, "u")
    .replace(/[Öö]/g, "o")
    .replace(/[Çç]/g, "c")
    .replace(/[À-ž]/g, (ch) => ch.normalize("NFKD").replace(/[\u0300-\u036f]/g, ""))
    .replace(/[آأإ]/g, "ا")
    .replace(/ي/g, "ی")
    .replace(/ك/g, "ک")
    .replace(/ة/g, "ه")
    .replace(/[\u200c\s]+/g, " ")
    .trim()
    .toLowerCase();
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    if (request.method === "OPTIONS") {
      return new Response(null, { headers: CORS_HEADERS });
    }

    const url = new URL(request.url);
    const path = url.pathname;

    try {
      if (request.method === "GET" && path === "/api/races") {
        const date = url.searchParams.get("date") || todayInTehran();
        const { results } = await env.DB.prepare(
          `SELECT id, race_date, track, race_number, title, distance_m, surface, start_time, updated_at
           FROM races WHERE race_date = ? ORDER BY track, race_number`
        ).bind(date).all();

        return Response.json({ date, races: results }, { headers: CORS_HEADERS });
      }

      if (request.method === "GET" && path.startsWith("/api/races/")) {
        const raceId = decodeURIComponent(path.replace("/api/races/", ""));
        const race = await env.DB.prepare(`SELECT * FROM races WHERE id = ?`).bind(raceId).first();
        if (!race) {
          return Response.json({ error: "Race not found" }, { status: 404, headers: CORS_HEADERS });
        }

        const { results: horses } = await env.DB.prepare(
          `SELECT * FROM horses WHERE race_id = ? AND COALESCE(scratched, 0) = 0 ORDER BY CAST(number AS INTEGER), number`
        ).bind(raceId).all();

        const { results: snapshots } = await env.DB.prepare(
          `SELECT normalized_name, source, raw_odds, raw_pct, captured_at
           FROM odds_snapshots WHERE race_id = ? ORDER BY captured_at ASC`
        ).bind(raceId).all();

        const latestTjkMs = (snapshots as any[])
          .filter((s) => s.source === "tjk")
          .reduce((mx, s) => Math.max(mx, Date.parse(s.captured_at) || 0), 0);
        const tjkOpeningCutoffMs = latestTjkMs > 0 ? latestTjkMs - 3 * 60 * 60 * 1000 : 0;

        const sourceMap: Record<string, Record<string, {
          openingOdds: number | null;
          liveOdds: number | null;
          livePct: number | null;
        }>> = {};

        for (const snap of snapshots as any[]) {
          const src = snap.source;
          const hName = snap.normalized_name;
          const snapMs = Date.parse(snap.captured_at) || 0;
          const allowOpening = src !== "tjk" || (snapMs >= tjkOpeningCutoffMs && (snap.raw_odds ?? 99) <= 20.0);

          if (!sourceMap[src]) sourceMap[src] = {};
          if (!sourceMap[src][hName]) {
            sourceMap[src][hName] = {
              openingOdds: allowOpening ? (snap.raw_odds ?? null) : null,
              liveOdds: snap.raw_odds ?? null,
              livePct: snap.raw_pct ?? null,
            };
          } else {
            if (snap.raw_odds != null) {
              if (sourceMap[src][hName].openingOdds == null && allowOpening) {
                sourceMap[src][hName].openingOdds = snap.raw_odds;
              }
              sourceMap[src][hName].liveOdds = snap.raw_odds;
            }
            if (snap.raw_pct != null) {
              sourceMap[src][hName].livePct = snap.raw_pct;
            }
          }
        }

        const deviggedBySource: Record<string, Record<string, number>> = {};
        for (const [src, horseObj] of Object.entries(sourceMap)) {
          const rawProbs: Record<string, number> = {};
          let sum = 0;
          for (const [hName, data] of Object.entries(horseObj)) {
            const oddsProb = data.liveOdds != null && data.liveOdds > 1.0 ? 100.0 / data.liveOdds : 0;
            const pctProb = data.livePct != null && data.livePct > 0 ? data.livePct : 0;
            const p = src === "tjk" && oddsProb > 0 && pctProb > 0
              ? (oddsProb * 0.8 + pctProb * 0.2) // گانیان بازار برد اصلی است؛ AGF فقط کمکی
              : pctProb > 0
              ? pctProb
              : oddsProb;

            if (p > 0) {
              rawProbs[hName] = p;
              sum += p;
            }
          }
          deviggedBySource[src] = {};
          if (sum > 0) {
            for (const [hName, p] of Object.entries(rawProbs)) {
              deviggedBySource[src][hName] = Number(((p / sum) * 100.0).toFixed(1));
            }
          }
        }

        const enrichedHorses = (horses as any[]).map((h) => {
          const norm = h.normalized_name;
          const siteBreakdown: Record<string, {
            opening_odds: number | null;
            live_odds: number | null;
            fair_prob_pct: number | null;
          }> = {};

          const probsForConsensus: number[] = [];
          for (const src of Object.keys(sourceMap)) {
            const raw = sourceMap[src][norm];
            const fairPct = deviggedBySource[src]?.[norm] ?? null;
            if (raw || fairPct != null) {
              siteBreakdown[src] = {
                opening_odds: raw?.openingOdds ?? null,
                live_odds: raw?.liveOdds ?? null,
                fair_prob_pct: fairPct,
              };
              if (fairPct != null) probsForConsensus.push(fairPct);
            }
          }

          const consensusPct = probsForConsensus.length > 0
            ? Number((probsForConsensus.reduce((a, b) => a + b, 0) / probsForConsensus.length).toFixed(1))
            : null;

          return {
            ...h,
            recent_digits: safeJsonArray(h.recent_digits),
            market_consensus_pct: consensusPct,
            sites: siteBreakdown,
          };
        });

        return Response.json({ race, horses: enrichedHorses }, { headers: CORS_HEADERS });
      }

      if (request.method === "POST" && path === "/api/ingest") {
        const auth = request.headers.get("Authorization") || "";
        if (!env.INGEST_SECRET || auth !== `Bearer ${env.INGEST_SECRET}`) {
          return Response.json({ error: "Unauthorized" }, { status: 401, headers: CORS_HEADERS });
        }

        let payload: IngestPayload;
        try {
          payload = (await request.json()) as IngestPayload;
        } catch {
          return Response.json({ error: "Invalid JSON" }, { status: 400, headers: CORS_HEADERS });
        }
        const invalid = validatePayload(payload);
        if (invalid) {
          return Response.json({ error: invalid }, { status: 400, headers: CORS_HEADERS });
        }
        const now = new Date().toISOString();
        const isCardSource = CARD_SOURCES.has(payload.source);

        await env.DB.prepare(
          `INSERT INTO races (id, race_date, track, race_number, title, distance_m, surface, start_time, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET
             title = COALESCE(NULLIF(excluded.title, ''), races.title),
             distance_m = COALESCE(excluded.distance_m, races.distance_m),
             surface = COALESCE(NULLIF(excluded.surface, ''), races.surface),
             start_time = COALESCE(NULLIF(excluded.start_time, ''), races.start_time),
             updated_at = excluded.updated_at`
        ).bind(
          payload.race_id,
          payload.race_date,
          payload.track,
          payload.race_number,
          payload.title,
          payload.distance_m ?? null,
          payload.surface ?? "",
          payload.start_time ?? "",
          now
        ).run();

        const statements: D1PreparedStatement[] = [];
        for (const h of payload.horses) {
          const norm = normalizeHorseName(h.name);
          if (!norm) continue;
          const horseId = `${payload.race_id}_${norm}`;

          statements.push(
            env.DB.prepare(
              `INSERT INTO horses (id, race_id, number, gate, name, normalized_name, weight_kg, rating, form_string, recent_digits, days_since_last, best_time_sec, s20_score, jockey, trainer, owner, card_source, scratched, last_seen_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
               ON CONFLICT(id) DO UPDATE SET
                 card_source = CASE WHEN excluded.card_source != '' THEN excluded.card_source ELSE horses.card_source END,
                 scratched = CASE WHEN excluded.card_source != '' THEN 0 ELSE horses.scratched END,
                 last_seen_at = CASE WHEN excluded.card_source != '' THEN excluded.last_seen_at ELSE horses.last_seen_at END,
                 number = COALESCE(NULLIF(excluded.number, ''), horses.number),
                 gate = COALESCE(excluded.gate, horses.gate),
                 weight_kg = COALESCE(excluded.weight_kg, horses.weight_kg),
                 rating = COALESCE(excluded.rating, horses.rating),
                 form_string = COALESCE(excluded.form_string, horses.form_string),
                 recent_digits = CASE WHEN excluded.recent_digits != '[]' THEN excluded.recent_digits ELSE horses.recent_digits END,
                 days_since_last = COALESCE(excluded.days_since_last, horses.days_since_last),
                 best_time_sec = COALESCE(excluded.best_time_sec, horses.best_time_sec),
                 s20_score = COALESCE(excluded.s20_score, horses.s20_score),
                 jockey = COALESCE(NULLIF(excluded.jockey, ''), horses.jockey),
                 trainer = COALESCE(NULLIF(excluded.trainer, ''), horses.trainer),
                 owner = COALESCE(NULLIF(excluded.owner, ''), horses.owner)`
            ).bind(
              horseId,
              payload.race_id,
              h.number,
              h.gate ?? null,
              h.name,
              norm,
              h.weight_kg ?? null,
              h.rating ?? null,
              h.form_string ?? null,
              JSON.stringify(h.recent_digits ?? []),
              h.days_since_last ?? null,
              h.best_time_sec ?? null,
              h.s20_score ?? null,
              h.jockey ?? "",
              h.trainer ?? "",
              h.owner ?? "",
              isCardSource ? payload.source : "",
              isCardSource ? now : ""
            )
          );

          if (h.odds != null || h.pct != null) {
            statements.push(
              env.DB.prepare(
                `INSERT INTO odds_snapshots (race_id, normalized_name, source, raw_odds, raw_pct, captured_at)
                 VALUES (?, ?, ?, ?, ?, ?)`
              ).bind(payload.race_id, norm, payload.source, h.odds ?? null, h.pct ?? null, now)
            );
          }
        }

        // اسب‌هایی که قبلاً از همین منبع کارت آمده بودند ولی در این ارسال نیستند = خط‌خورده
        if (isCardSource && payload.horses.length >= 2) {
          statements.push(
            env.DB.prepare(
              `UPDATE horses SET scratched = 1
               WHERE race_id = ? AND card_source = ? AND last_seen_at != ?`
            ).bind(payload.race_id, payload.source, now)
          );
        }

        for (let i = 0; i < statements.length; i += 40) {
          await env.DB.batch(statements.slice(i, i + 40));
        }

        return Response.json({ ok: true, horses_processed: payload.horses.length }, { headers: CORS_HEADERS });
      }

      return Response.json({ status: "AsbDavani Hub API Online" }, { headers: CORS_HEADERS });
    } catch (err: any) {
      return Response.json({ error: err?.message || "Internal error" }, { status: 500, headers: CORS_HEADERS });
    }
  },

  async scheduled(_controller: any, env: Env, _ctx: any): Promise<void> {
    // دیتای قدیمی برای آموزش مدل لازم است؛ فقط snapshotهای خیلی قدیمی پاک می‌شوند
    const cutoff = new Date(Date.now() - SNAPSHOT_RETENTION_DAYS * 24 * 60 * 60 * 1000).toISOString();
    await env.DB.prepare(`DELETE FROM odds_snapshots WHERE captured_at < ?`).bind(cutoff).run();
  },
};
