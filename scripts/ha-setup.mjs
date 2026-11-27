// First-time setup of the dev Home Assistant, idempotent: finishes onboarding with the dev user and
// adds the Ventilation Pro config entry, the Dev House rooms and its dashboard, through the same
// REST and websocket endpoints the frontend uses. It only ever adds what is missing; it never
// changes or removes a room you set up yourself. Node 22, no deps.
const BASE = process.env.HA_URL ?? "http://localhost:8124";
const USERNAME = process.env.HASS_USERNAME ?? "dev";
const PASSWORD = process.env.HASS_PASSWORD ?? "dev";
const CLIENT_ID = `${BASE}/`;

async function call(path, { method = "GET", body, token, form } = {}) {
  const headers = {};
  if (token) headers.authorization = `Bearer ${token}`;
  if (body && !form) headers["content-type"] = "application/json";
  const res = await fetch(BASE + path, {
    method,
    headers,
    signal: AbortSignal.timeout(15000),
    body: form ? new URLSearchParams(body) : body ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  if (!res.ok) throw new Error(`${method} ${path} → ${res.status} ${text.slice(0, 200)}`);
  return text ? JSON.parse(text) : null;
}

async function tokenFromCode(code) {
  const res = await call("/auth/token", {
    method: "POST",
    form: true,
    body: { grant_type: "authorization_code", code, client_id: CLIENT_ID },
  });
  return res.access_token;
}

async function onboard() {
  // Home Assistant removes the onboarding endpoint once onboarding is complete.
  const steps = await call("/api/onboarding").catch((err) => {
    if (String(err.message).includes("404")) return [];
    throw err;
  });
  const pending = new Set(steps.filter((s) => !s.done).map((s) => s.step));
  if (pending.size === 0) return null;
  let token;
  if (pending.has("user")) {
    const res = await call("/api/onboarding/users", {
      method: "POST",
      body: {
        client_id: CLIENT_ID,
        name: USERNAME,
        username: USERNAME,
        password: PASSWORD,
        language: "en",
      },
    });
    token = await tokenFromCode(res.auth_code);
    console.log(`created user ${USERNAME}`);
  } else {
    token = await login();
  }
  if (pending.has("core_config"))
    await call("/api/onboarding/core_config", { method: "POST", token, body: {} });
  if (pending.has("analytics"))
    await call("/api/onboarding/analytics", { method: "POST", token, body: {} });
  if (pending.has("integration")) {
    await call("/api/onboarding/integration", {
      method: "POST",
      token,
      body: { client_id: CLIENT_ID, redirect_uri: CLIENT_ID },
    });
  }
  console.log("onboarding done");
  return token;
}

async function login() {
  const flow = await call("/auth/login_flow", {
    method: "POST",
    body: { client_id: CLIENT_ID, handler: ["homeassistant", null], redirect_uri: CLIENT_ID },
  });
  const res = await call(`/auth/login_flow/${flow.flow_id}`, {
    method: "POST",
    body: { client_id: CLIENT_ID, username: USERNAME, password: PASSWORD },
  });
  if (res.type !== "create_entry")
    throw new Error(`login failed: ${JSON.stringify(res).slice(0, 200)}`);
  return tokenFromCode(res.result);
}

const DOMAIN = "ventilation_pro";

// The rooms of the Dev House. A contact is [object id, is a door, has a shutter]; `handle` is a
// sensor that tells tilted from open; `covered` the glass factor while the shutters are closed.
const ROOMS = [
  { name: "Living room", sensors: ["living_room_thermostat"], contacts: [["terrace_door", true, true]], glass: 0.7, covered: 0.8 },
  { name: "Kitchen", sensors: ["kitchen_thermostat"], contacts: [["kitchen_window", false, false]], glass: 0.7 },
  { name: "Hallway", sensors: ["hallway_thermostat"], contacts: [["front_door", true, false]], glass: 0.7 },
  {
    name: "Bedroom",
    sensors: ["bedroom_thermostat"],
    contacts: [["bedroom_window_left", false, true], ["bedroom_window_right", false, true]],
    glass: 0.65,
    covered: 0.75,
  },
  { name: "Nursery", sensors: ["nursery_thermostat"], contacts: [["nursery_window", false, true]], glass: 0.65, covered: 0.75 },
  { name: "Bathroom", sensors: ["bathroom_thermostat", "bathroom_hygrometer"], contacts: [], glass: 0.7, handle: "bathroom_window_handle" },
  {
    name: "Attic office",
    sensors: ["attic_office_thermostat_front", "attic_office_thermostat_back"],
    contacts: [["attic_office_window_front", false, false], ["attic_office_window_back", false, false]],
    glass: 0.55,
  },
];

async function ensureConfigEntry(token) {
  const path = `/api/config/config_entries/entry?domain=${DOMAIN}`;
  let entries = await call(path, { token });
  if (!entries.length) {
    const flow = await call("/api/config/config_entries/flow", {
      method: "POST",
      token,
      body: { handler: DOMAIN },
    });
    // The house form: the Dev House's weather station, everything else at its defaults.
    const done = await call(`/api/config/config_entries/flow/${flow.flow_id}`, {
      method: "POST",
      token,
      body: {
        outdoor_temperature: "sensor.outdoor_temperature",
        outdoor_humidity: "sensor.outdoor_humidity",
        thresholds: {},
        limits: {},
      },
    });
    if (done.type !== "create_entry")
      throw new Error(`house flow: ${JSON.stringify(done).slice(0, 200)}`);
    entries = await call(path, { token });
    console.log("Ventilation Pro entry: created");
  }
  // Home Assistant answers the API while it is still setting up integrations: wait for ours.
  for (let i = 0; entries[0].state !== "loaded" && i < 30; i++) {
    await new Promise((r) => setTimeout(r, 2000));
    entries = await call(path, { token });
  }
  console.log(`Ventilation Pro entry: ${entries[0].state}`);
  return entries[0].entry_id;
}

async function ensureRooms(token, c, entryId) {
  const existing = new Set(
    (await c.send({ type: "config_entries/subentries/list", entry_id: entryId })).map((s) => s.title),
  );
  let added = 0;
  for (const room of ROOMS) {
    const { name, sensors, contacts } = room;
    if (existing.has(name)) continue;
    const flow = await call("/api/config/config_entries/subentries/flow", {
      method: "POST",
      token,
      body: { handler: [entryId, "room"] },
    });
    const first = {
      name,
      humidity_sensors: sensors.map((s) => `sensor.${s}_humidity`),
      contacts: contacts.map(([id]) => `binary_sensor.${id}`),
      glass_factor: room.glass,
    };
    if (room.handle) first.position_contact = `sensor.${room.handle}`;
    if (room.covered) first.glass_factor_covered = room.covered;
    const details = await call(`/api/config/config_entries/subentries/flow/${flow.flow_id}`, {
      method: "POST",
      token,
      body: first,
    });
    if (details.step_id !== "details")
      throw new Error(`room ${name}: ${JSON.stringify(details).slice(0, 200)}`);
    const second = {};
    sensors.forEach((s, i) => (second[`temperature_${i + 1}`] = `sensor.${s}_temperature`));
    contacts.forEach(([id, door, shutter], i) => {
      second[`door_${i + 1}`] = door;
      if (shutter) second[`cover_${i + 1}`] = `cover.${id}_shutter`;
    });
    const done = await call(`/api/config/config_entries/subentries/flow/${flow.flow_id}`, {
      method: "POST",
      token,
      body: second,
    });
    if (done.type !== "create_entry")
      throw new Error(`room ${name}: ${JSON.stringify(done).slice(0, 200)}`);
    added += 1;
  }
  console.log(`rooms: ${added} created, ${ROOMS.length - added} already present`);
}

/** A websocket session: `send(message)` resolves with the result. */
async function connect(token) {
  const ws = new WebSocket(BASE.replace(/^http/, "ws") + "/api/websocket");
  const queue = [];
  const waiters = [];
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (waiters.length) waiters.shift()(m);
    else queue.push(m);
  };
  // Every wait times out, so a Home Assistant that is still starting leads to a retry, not a hang.
  const timeout = (what) =>
    new Promise((_, reject) => setTimeout(() => reject(new Error(`websocket: no ${what}`)), 15000));
  const next = () =>
    Promise.race([
      queue.length ? Promise.resolve(queue.shift()) : new Promise((r) => waiters.push(r)),
      timeout("answer"),
    ]);
  await Promise.race([new Promise((r) => (ws.onopen = r)), timeout("connection")]);
  await next(); // auth_required
  ws.send(JSON.stringify({ type: "auth", access_token: token }));
  await next(); // auth_ok
  let id = 1;
  return {
    async send(message) {
      ws.send(JSON.stringify({ id: id++, ...message }));
      const res = await next();
      if (res.success === false) throw new Error(`${message.type}: ${res.error?.message}`);
      return res.result;
    },
    close: () => ws.close(),
  };
}

// The Dev House dashboard: the weather and the house's count, then one section per room with its
// recommendation, its contacts (tap opens or closes them) and its sensors.
const slug = (name) => name.toLowerCase().replaceAll(" ", "_");
const contactTile = (id) => ({
  type: "tile",
  entity: `binary_sensor.${id}`,
  tap_action: {
    action: "perform-action",
    perform_action: "dev_house.set_window",
    target: {},
    data: { entity_id: [`binary_sensor.${id}`] },
  },
});

function dashboardConfig() {
  const house = {
    type: "grid",
    cards: [
      { type: "heading", heading: "House", icon: "mdi:home-thermometer" },
      { type: "tile", entity: "sensor.outdoor_temperature", name: "Outdoor" },
      { type: "tile", entity: "sensor.outdoor_humidity", name: "Outdoor" },
      { type: "tile", entity: "sensor.ventilation_outdoor_absolute_humidity", name: "Outdoor" },
      { type: "tile", entity: "sensor.ventilation_rooms_to_ventilate" },
      {
        type: "markdown",
        content:
          "Tap a window or door to open or close it. Developer tools → Actions has " +
          "`dev_house.set_window` (also *tilted*), `dev_house.set_cover`, `dev_house.set_outdoor`, " +
          "`dev_house.add_moisture` (a shower) and `dev_house.drop_sensor`.",
      },
    ],
  };
  const rooms = ROOMS.map(({ name, sensors, contacts, handle }) => ({
    type: "grid",
    cards: [
      { type: "heading", heading: name },
      {
        type: "tile",
        entity: `sensor.${slug(name)}_ventilation`,
        name: "Ventilation",
        grid_options: { columns: 12 },
        state_content: ["state", "remaining_minutes", "minutes", "waiting_for", "opening"],
      },
      { type: "tile", entity: `sensor.${slug(name)}_ventilation_humidity`, name: "Humidity" },
      { type: "tile", entity: `sensor.${slug(name)}_ventilation_moisture_excess`, name: "Excess" },
      { type: "tile", entity: `sensor.${slug(name)}_ventilation_dew_point`, name: "Dew point" },
      { type: "tile", entity: `binary_sensor.${slug(name)}_ventilation_condensation_risk`, name: "Condensation risk" },
      ...contacts.flatMap(([id, , shutter]) => [
        contactTile(id),
        ...(shutter ? [{ type: "tile", entity: `cover.${id}_shutter`, features: [{ type: "cover-open-close" }] }] : []),
      ]),
      ...(handle ? [{ type: "tile", entity: `sensor.${handle}` }, contactTile(handle.replace("_handle", ""))] : []),
      ...sensors.flatMap((s) => [
        { type: "tile", entity: `sensor.${s}_temperature` },
        { type: "tile", entity: `sensor.${s}_humidity` },
      ]),
    ],
  }));
  return {
    title: "Dev House",
    views: [{ title: "House", path: "house", type: "sections", max_columns: 4, sections: [house, ...rooms] }],
  };
}

async function ensureDashboard(c) {
  const dashboards = await c.send({ type: "lovelace/dashboards/list" });
  if (!dashboards.some((d) => d.url_path === "dev-house")) {
    await c.send({
      type: "lovelace/dashboards/create",
      url_path: "dev-house",
      title: "Dev House",
      icon: "mdi:home-thermometer",
      show_in_sidebar: true,
      require_admin: false,
      mode: "storage",
    });
  }
  // Always rewritten, so changes here reach existing dev instances.
  await c.send({ type: "lovelace/config/save", url_path: "dev-house", config: dashboardConfig() });
  console.log("dashboard: Dev House saved");
}

async function main() {
  const onboarded = await onboard();
  const token = onboarded ?? (await login());
  const session = await connect(token);
  // VENTILATION_SETUP_ENTRY=0 leaves adding the integration and its rooms to you, to try the
  // setup in the UI.
  if (process.env.VENTILATION_SETUP_ENTRY !== "0") {
    const entryId = await ensureConfigEntry(token);
    await ensureRooms(token, session, entryId);
  }
  await ensureDashboard(session);
  session.close();
}

// Home Assistant answers the API before every component is ready; retry a few times on start.
for (let attempt = 1; ; attempt++) {
  try {
    await main();
    break;
  } catch (err) {
    if (attempt >= 10) throw err;
    console.log(`not ready yet (${err.message.slice(0, 80)}), retrying…`);
    await new Promise((r) => setTimeout(r, 3000));
  }
}
console.log(`ready: ${BASE}  (user ${USERNAME} / ${PASSWORD})`);
// A websocket of a failed attempt may still be open; it must not keep the script alive.
process.exit(0);
