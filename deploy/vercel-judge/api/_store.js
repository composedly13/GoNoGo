const KEY = "gonogo:judge:state";

function settings() {
  const url = process.env.UPSTASH_REDIS_REST_URL || process.env.KV_REST_API_URL;
  const token = process.env.UPSTASH_REDIS_REST_TOKEN || process.env.KV_REST_API_TOKEN;
  if (!url || !token) throw new Error("store_not_configured");
  return { url: url.replace(/\/$/, ""), token };
}

async function command(...args) {
  const { url, token } = settings();
  const response = await fetch(url, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify(args),
  });
  if (!response.ok) throw new Error(`store_${response.status}`);
  const payload = await response.json();
  if (payload.error) throw new Error("store_command_failed");
  return payload.result;
}

exports.readState = async function readState() {
  const raw = await command("GET", KEY);
  return raw ? JSON.parse(raw) : null;
};

exports.writeState = async function writeState(value) {
  await command("SET", KEY, JSON.stringify(value), "EX", 20);
};
