const { readState } = require("./_store");

module.exports = async function handler(req, res) {
  res.setHeader("Cache-Control", "no-store, max-age=0");
  if (req.method !== "GET") return res.status(405).json({ connected: false, error: "method" });
  try {
    const state = await readState();
    if (!state) return res.status(200).json({ connected: false, error: "waiting" });
    const age_s = Math.max(0, (Date.now() - Date.parse(state.published_at)) / 1000);
    return res.status(200).json({ connected: age_s <= 5, age_s, state });
  } catch (error) {
    return res.status(200).json({ connected: false, error: "store_unavailable" });
  }
};
