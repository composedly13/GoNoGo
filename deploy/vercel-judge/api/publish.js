const crypto = require("crypto");
const { writeState } = require("./_store");

function sameSecret(given, expected) {
  const a = Buffer.from(given || "");
  const b = Buffer.from(expected || "");
  return a.length === b.length && a.length > 0 && crypto.timingSafeEqual(a, b);
}

function valid(body) {
  return body && typeof body === "object" && body.schema_version === "1.0" &&
    typeof body.published_at === "string" && typeof body.scene === "object" &&
    typeof body.counts === "object" && Array.isArray(body.timeline) && body.timeline.length <= 8;
}

module.exports = async function handler(req, res) {
  res.setHeader("Cache-Control", "no-store");
  if (req.method !== "POST") return res.status(405).json({ ok: false, error: "method" });
  const expected = process.env.JUDGE_INGEST_TOKEN || "";
  const given = (req.headers.authorization || "").replace(/^Bearer\s+/i, "");
  if (!sameSecret(given, expected)) return res.status(403).json({ ok: false, error: "auth" });
  const length = Number(req.headers["content-length"] || 0);
  if (length > 32768 || !valid(req.body)) return res.status(400).json({ ok: false, error: "schema" });
  try {
    await writeState(req.body);
    return res.status(202).json({ ok: true });
  } catch (error) {
    return res.status(503).json({ ok: false, error: "store_unavailable" });
  }
};
