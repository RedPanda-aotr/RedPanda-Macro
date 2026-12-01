// RedPanda Macro - Discord DM relay (Cloudflare Worker).
// Holds the bot token so it never ships inside the program.
// Secrets/variables to set in Cloudflare:  BOT_TOKEN (secret), GUILD_ID (text)

const ALLOWED_ITEMS = [   // items that can send a "rare drop" DM
  "Body Fragment", "Offense Fragment", "Support Fragment", "Defense Fragment",
  "Colossal Serum", "Beast Serum", "Female Serum", "Armoured Serum",
  "Attack Serum", "Colossal Shard", "Attack Scars", "Colossal Scars",
  "Female Scars", "Scrolls", "Slime Pal", "Mythical Perk",
  "Atomic Armageddon", "Scarlet Blossom", "Crystal Necklace", "Scarf",
  "Scorched Cloak", "Counter Guard", "Primordial Devil",
  "Brute Force", "Noxious Blood", "Void's Call",
];
const SUMMARY_ITEMS = [   // everything that can appear in the session summary
  "Body Fragment", "Offense Fragment", "Support Fragment", "Defense Fragment",
  "Colossal Serum", "Beast Serum", "Female Serum", "Armoured Serum",
  "Attack Serum", "Armour Shard", "Armoured Shard", "Attack Shard", "Colossal Shard",
  "Female Shard", "Attack Scars", "Colossal Scars", "Female Scars",
  "Scrolls", "Slime Pal", "Grimmjow's Mask", "Midnight Mask",
  "Mythical Perk", "Legendary Perk", "Epic Perk", "Atomic",
  "Atomic Armageddon", "Balance", "Duality", "Fractured Surge",
  "Kitsune", "Kitsune Mask", "Atomic Bomb", "Scarlet Blossom", "Crystal Necklace", "Hoodie",
  "Reiner Attire", "Scarf", "Scorched Cloak", "Warriors Medallion",
  "Counter Guard", "Brute Force", "Noxious Blood", "Void's Call", "Primordial Devil", "Sweater", "Cloak", "Young Annie's Rain Poncho", "Lantern", "Herbal Magic",
  "Celestial", "Sleeping Mask", "Aspiring Warriors Attire", "Key", "Journal", "Hardened Blade", "Shogun's Helm", "Recon Visor",
  "Ring", "Mushroom Cloud", "Blazing Veil", "Superheated",
  "Blue Lightning", "Young Annie's Attire", "Emperor's Keys", "Gold", "Exp", "Gems",
];
const API = "https://discord.com/api/v10";
const recent = new Map();            // best-effort rate limit: "user:type" -> last time (ms)
const MIN_GAP_MS = 15000;            // at most one DM of the same kind per user per 15s

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json" } });

async function discord(env, path, method = "GET", body) {
  return fetch(API + path, {
    method,
    headers: {
      Authorization: `Bot ${env.BOT_TOKEN}`,
      "Content-Type": "application/json",
      "User-Agent": "DiscordBot (redpanda-macro-relay, 1.0)",
    },
    body: body ? JSON.stringify(body) : undefined,
  });
}

function short(n) {
  n = Math.max(0, Math.floor(Number(n) || 0));
  for (const [div, suf] of [[1e9, "B"], [1e6, "M"], [1e3, "k"]]) {
    if (n >= div) {
      const v = n / div;
      return (v < 100 ? v.toFixed(1).replace(/\.0$/, "") : String(Math.round(v))) + suf;
    }
  }
  return String(n);
}

const COLORS = { blue: 0x3b82f6, gold: 0xfbbf24, red: 0xf87171, green: 0x34d399 };
const ICONS = {
  "Offense Fragment": "🟥", "Support Fragment": "🟩", "Defense Fragment": "🟦",
  "Body Fragment": "🔶", "Colossal Serum": "🧪", "Beast Serum": "🧪", "Female Serum": "🧪",
  "Armoured Serum": "🧪", "Attack Serum": "🧪", Scrolls: "📜", "Slime Pal": "🫧",
  "Grimmjow's Mask": "🎭", "Midnight Mask": "🎭", "Mythical Perk": "🔴",
  "Legendary Perk": "🟡", "Epic Perk": "🟣",
  "Counter Guard": "🔴", "Brute Force": "🔴", "Noxious Blood": "🔴", "Void's Call": "🔴",
  "Attack Scars": "🔴", "Colossal Scars": "🔴", "Female Scars": "🔴",
  "Emperor's Keys": "🔑", "Atomic Bomb": "🟡", "Scorched Cloak": "🔴", "Fractured Surge": "🟡", "Hoodie": "🟡", "Crystal Necklace": "🔴", "Sweater": "🟡",
  "Armour Shard": "🟨", "Armoured Shard": "🟨", "Attack Shard": "🟨",
  "Colossal Shard": "🟨", "Female Shard": "🟨",
  Gold: "🪙", Exp: "✨", Gems: "💎",
};
const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), hi);

// Builds a Discord embed (the boxed, coloured message). Returns null for invalid requests.
function buildEmbed(d) {
  const wins = clamp(parseInt(d.wins) || 0, 0, 999999);
  const losses = clamp(parseInt(d.losses) || 0, 0, 999999);
  const base = {
    author: { name: "RedPanda Macro" },
    footer: { text: "RedPanda Macro" },
    timestamp: new Date().toISOString(),
  };

  if (d.type === "test") {
    return { ...base, color: COLORS.green, title: "✅ Alerts are working",
      description: "You'll get a message here when a rare item drops, the macro gets stuck, or a session ends." };
  }

  if (d.type === "fragment") {
    if (!ALLOWED_ITEMS.includes(d.item)) return null;
    const amount = clamp(parseInt(d.amount) || 1, 1, 9999);
    return { ...base, color: COLORS.gold, title: "✨ Rare drop!",
      description: `${ICONS[d.item] || "🔹"} **${amount}× ${d.item}**`,
      fields: [
        { name: "Wins this session", value: String(wins), inline: true },
        { name: "Losses this session", value: String(losses), inline: true },
      ] };
  }

  if (d.type === "stuck") {
    const mins = clamp(parseInt(d.minutes) || 0, 0, 9999);
    const usual = clamp(parseFloat(d.usual) || 0, 0, 9999).toFixed(1);
    return { ...base, color: COLORS.red, title: "⚠️ Macro may be stuck",
      description: `No mission result for **${mins} min**.`,
      fields: [{ name: "Usually", value: `about ${usual} min per mission`, inline: true }] };
  }

  if (d.type === "summary") {
    const games = clamp(parseInt(d.games) || 0, 0, 999999);
    const mins = clamp(parseInt(d.minutes) || 0, 0, 99999);
    const per = clamp(parseFloat(d.per_hour) || 0, 0, 99999).toFixed(1);
    const pct = games ? Math.round((wins / games) * 100) : 0;
    const ran = mins < 1 ? "under 1m" : `${Math.floor(mins / 60)}h ${mins % 60}m`;
    const noun = d.kind === "raid"
      ? (d.raid_type === "colossal" ? "Colossal raids" : d.raid_type === "female" ? "Female raids" : "Raids")
      : d.kind === "mission" ? "Missions" : "Games";
    const items = SUMMARY_ITEMS
      .filter((n) => d.items && Number(d.items[n]) > 0)
      .map((n) => `${ICONS[n] || "🔹"} **${short(Math.min(Number(d.items[n]), 1e12))}** ${n}`);
    const every = clamp(parseInt(d.every) || 60, 1, 1440);
    const label = every === 60 ? "Hourly" : every % 60 === 0 ? `${every / 60}-hour` : `${every}-minute`;
    return { ...base, color: COLORS.blue, title: d.hourly === true ? `⏱️ ${label} summary` : "📊 Session summary",
      fields: [
        { name: noun, value: String(games), inline: true },
        { name: "Win rate", value: `${pct}%`, inline: true },
        { name: "Ran for", value: ran, inline: true },
        { name: `${noun} / hour`, value: per, inline: true },
        { name: "Items gained", value: items.length ? items.join("\n") : "None", inline: false },
      ] };
  }
  return null;
}

export default {
  async fetch(request, env) {
    if (request.method !== "POST") return json({ ok: false, error: "POST only" }, 405);
    let d;
    try { d = await request.json(); } catch { return json({ ok: false, error: "bad json" }, 400); }

    const uid = String(d.user_id || "");
    if (!/^\d{15,22}$/.test(uid)) return json({ ok: false, error: "invalid user id" }, 400);
    const embed = buildEmbed(d);
    if (!embed) return json({ ok: false, error: "invalid message" }, 400);

    const key = `${uid}:${d.type}:${d.type === "fragment" ? d.item : d.hourly === true ? "hourly" : ""}`;
    const now = Date.now();
    if (now - (recent.get(key) || 0) < MIN_GAP_MS) return json({ ok: false, error: "slow down" }, 429);
    recent.set(key, now);
    if (recent.size > 5000) recent.clear();

    // only people who are in your server can be messaged
    const m = await discord(env, `/guilds/${env.GUILD_ID}/members/${uid}`);
    if (m.status === 404) return json({ ok: false, error: "not in the server" }, 403);
    if (!m.ok) return json({ ok: false, error: `member check failed (${m.status})` }, 502);

    const ch = await discord(env, "/users/@me/channels", "POST", { recipient_id: uid });
    if (!ch.ok) return json({ ok: false, error: `could not open DM (${ch.status})` }, 502);
    const { id } = await ch.json();
    const sent = await discord(env, `/channels/${id}/messages`, "POST", { embeds: [embed] });
    if (!sent.ok) return json({ ok: false, error: `Discord refused the DM (${sent.status}); DMs may be off` }, 502);
    return json({ ok: true });
  },
};
