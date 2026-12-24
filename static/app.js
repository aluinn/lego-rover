/*
  app.js: connects the page to the server in app.py.

  It sends button presses, asks the server for news a few times a second, and
  shows the answers. All decisions about the rover are made in Python.
*/

const $ = (id) => document.getElementById(id);

// Each open page gets its own id, so the server knows which one is in charge.
let pageId = "";
let lastEntry = 0;          // the newest log entry we have shown
let latest = null;          // the newest status report
let shownNotice = null;     // what the notice panel is showing, if anything
let takenOver = false;      // true if the rover page was opened somewhere else

/* ---- talking to the server ---------------------------------------------- */

async function send(method, path, body, options = {}) {
  const response = await fetch(path, {
    method,
    headers: { "X-Rover-Page": pageId, "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
    ...options,
  });
  return response.json();
}

// Ask for news, show it, then ask again shortly.
async function poll() {
  const askedAs = pageId;
  try {
    const answer = await send("GET", `/api/status?after=${lastEntry}`);
    if (askedAs !== pageId) return;           // the page restarted meanwhile
    if (answer.taken_over) return showTakenOver();
    if (answer.say_hello) {                   // the server was restarted
      lastEntry = 0;                          // its log starts again from 1
      return start();
    }
    if (shownNotice === "server") hideNotice();
    show(answer);
  } catch {
    showServerGone();
  }
  if (askedAs === pageId) setTimeout(poll, latest?.doing ? 150 : 500);
}

/* ---- buttons -------------------------------------------------------------- */

async function press(path, body) {
  try {
    const answer = await send("POST", path, body);
    if (answer.taken_over) return showTakenOver();
    if (answer.help) showHelp(answer.help);
    return answer;
  } catch {
    showServerGone();
  }
}

$("connect").addEventListener("click", async () => {
  hideNotice();
  if (latest?.mode === "real") showLooking();
  setDoing("connecting");
  const answer = await press("/api/connect");
  if (answer?.ok && shownNotice === "looking") hideNotice();
});
$("disconnect").addEventListener("click", () => press("/api/disconnect"));
$("blink").addEventListener("click", () => {
  setDoing("blinking the light");
  press("/api/blink");
});
$("hub-is-off").addEventListener("click", async () => {
  await press("/api/hub-is-off");
  hideNotice();
});
$("notice-close").addEventListener("click", hideNotice);

$("mode-switch").addEventListener("change", (event) => {
  if (shownNotice !== "moving") hideNotice();
  press("/api/mode", { mode: event.target.value });
});

$("stop").addEventListener("click", async () => {
  try {
    const answer = await send("POST", "/api/stop");
    if (answer.danger) {
      showNotice("stop-failed", {
        error: true,
        kind: "Stop failed",
        title: "STOP may not have reached the rover",
        reason: answer.message,
        steps: ["Switch the hub off now: hold its green button until the light goes out."],
      });
    }
  } catch {
    showServerGone();
  }
});

// Grey out the buttons at once, without waiting for the next status report.
function setDoing(doing) {
  if (!latest) return;
  latest.doing = doing;
  showConnection(latest);
}

/* ---- showing the status --------------------------------------------------- */

const MODE_NAMES = { simulator: "Simulator", real: "Real rover" };
const CONNECTION_NAMES = {
  disconnected: "Not connected",
  connecting: "Connecting",
  connected: "Connected",
  lost: "Connection lost",
};

function show(status) {
  latest = status;
  showConnection(status);
  showReadings(status);
  showLog(status);
  drawMap(status);

  if (status.may_be_moving) showMayBeMoving();
  else if (shownNotice === "moving") hideNotice();
}

function setStatus(id, text, look) {
  $(id).className = look ? `status ${look}` : "status";
  $(id).lastElementChild.textContent = text;
}

function showConnection({ mode, connection, doing }) {
  const connected = connection === "connected";
  const connecting = doing === "connecting";

  setStatus("mode-status", MODE_NAMES[mode], "is-on");
  if (connecting) setStatus("connection-status", "Connecting", "is-busy");
  else setStatus("connection-status", CONNECTION_NAMES[connection],
    { connected: "is-on", lost: "is-error" }[connection]);

  document.querySelector(`#mode-switch input[value="${mode}"]`).checked = true;
  $("mode-switch").disabled = Boolean(doing);
  $("connect").disabled = connected || Boolean(doing);
  $("disconnect").disabled = !connected || Boolean(doing);
  $("blink").disabled = !connected || Boolean(doing);

  $("map-title").textContent = mode === "real" ? "Estimated path" : "Map · from above";
  $("log-status").textContent = MODE_NAMES[mode];
}

function setValue(id, text, isEmpty) {
  $(id).textContent = text;
  $(id).classList.toggle("is-empty", isEmpty);
}

function showReadings({ mode, connection, battery, devices }) {
  const connected = connection === "connected";

  // Battery
  if (battery !== null) {
    setValue("battery-value", `${battery}%`, false);
    $("battery-caption").textContent = "Reported by the hub";
  } else if (mode === "simulator") {
    setValue("battery-value", "None", true);
    $("battery-caption").textContent = "The simulator has no battery";
  } else {
    setValue("battery-value", connected ? "Waiting" : "Unknown", true);
    $("battery-caption").textContent = connected ? "The hub has not reported it yet" : "Connect to read it";
  }

  // Distance sensor
  const sensorPort = devices && Object.keys(devices).find((port) => devices[port]?.includes("distance"));
  if (!connected) {
    setValue("distance-value", "Unknown", true);
    $("distance-caption").textContent = "Connect to look for a sensor";
  } else if (sensorPort) {
    setValue("distance-value", `Sensor on port ${sensorPort}`, true);
    $("distance-caption").textContent = "Live readings come in Phase 2";
  } else {
    setValue("distance-value", "Not attached", true);
    $("distance-caption").textContent = "No distance sensor found";
  }

  // Ports A to D
  for (const port of ["A", "B", "C", "D"]) {
    const name = devices ? devices[port] : undefined;
    $(`device-${port}`).textContent = name ?? (devices ? "Not attached" : "Unknown");
    $(`device-${port}`).classList.toggle("is-empty", !name);
  }
  const attached = devices ? Object.values(devices).filter(Boolean).length : 0;
  $("devices-status").textContent = devices ? `${attached} attached` : "";
}

function showLog({ log }) {
  if (!log.length) return;
  $("log-empty").hidden = true;
  const box = $("log");
  const wasAtBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;

  for (const entry of log) {
    const item = document.createElement("div");
    item.className = entry.kind === "error" ? "entry is-error" : "entry";
    const label = document.createElement("p");
    label.textContent = entry.kind === "error"
      ? "error"
      : `manual → ${entry.mode === "real" ? "rover" : "simulator"}`;
    const text = document.createElement("p");
    text.textContent = entry.text;
    item.append(label, text);
    box.append(item);
    lastEntry = entry.id;
  }
  if (wasAtBottom) box.scrollTop = box.scrollHeight;
}

/* ---- help and warnings ---------------------------------------------------- */

function showNotice(name, { error, kind, title, reason, detail, steps, askIfOff, stay }) {
  if (shownNotice === name) return;
  shownNotice = name;
  $("notice").classList.toggle("is-error", Boolean(error));
  $("notice-kind").textContent = kind;
  $("notice-title").textContent = title;
  $("notice-reason").textContent = reason;
  $("notice-detail").textContent = detail ?? "";
  $("notice-steps").replaceChildren(...steps.map((step) => {
    const item = document.createElement("li");
    item.textContent = step;
    return item;
  }));
  $("hub-is-off").hidden = !askIfOff;
  $("notice-close").hidden = Boolean(stay);
  $("notice").hidden = false;
}

function hideNotice() {
  shownNotice = null;
  $("notice").hidden = true;
}

function showHelp(help) {
  if (shownNotice === "moving") return; // that warning matters more
  shownNotice = null;
  showNotice("help", { ...help, error: true, kind: "Connection problem" });
}

function showLooking() {
  showNotice("looking", {
    kind: "Connecting",
    title: "Looking for the hub",
    reason: "This can take up to 20 seconds.",
    steps: [
      "Press the green button on the hub now. Its light should blink.",
      "If macOS asks to use Bluetooth, choose Allow.",
    ],
  });
}

function showMayBeMoving() {
  showNotice("moving", {
    error: true,
    stay: true,
    askIfOff: true,
    kind: "Connection lost",
    title: "The rover may still be moving",
    reason: "Bluetooth dropped, so STOP cannot reach it.",
    steps: [
      "Pick the rover up, or keep clear of its wheels.",
      "Switch the hub off: hold its green button until the light goes out.",
      "Then press “The hub is off”, and connect again when you are ready.",
    ],
  });
}

function showServerGone() {
  if (takenOver) return;
  if (latest) {
    latest.doing = "waiting for the server"; // greys out the buttons
    showConnection(latest);
  }
  setStatus("connection-status", "Server stopped", "is-error");
  showNotice("server", {
    error: true,
    stay: true,
    kind: "Server stopped",
    title: "This page has lost touch with python app.py",
    reason: "Nothing here works until it is running again.",
    steps: [
      "If the rover is moving, switch the hub off: hold its green button until the light goes out.",
      "Look at your terminal window for an error message.",
      "Run python app.py again. This page will reconnect by itself.",
    ],
  });
}

function showTakenOver() {
  takenOver = true;
  if (latest) {
    latest.doing = "open somewhere else";
    showConnection(latest);
  }
  setStatus("connection-status", "Open elsewhere", "is-error");
  shownNotice = null;
  showNotice("taken-over", {
    error: true,
    stay: true,
    kind: "Open somewhere else",
    title: "Another tab is in charge of the rover",
    reason: "Only one page can drive at a time. STOP still works here.",
    steps: ["Close this tab, or reload it to take over."],
  });
}

/* ---- opening and closing the page ----------------------------------------- */

async function start() {
  pageId = crypto.randomUUID();
  takenOver = false;
  try {
    await send("POST", "/api/hello");
  } catch {
    // poll() will show that the server has stopped, and keep trying
  }
  poll();
}

// Tell the server when the page closes, so it can stop the motors.
// "keepalive" lets the message finish after the page has gone.
window.addEventListener("pagehide", () => {
  send("POST", "/api/bye", undefined, { keepalive: true }).catch(() => {});
});

// The Back button can bring back a page that has already said goodbye.
window.addEventListener("pageshow", (event) => {
  if (event.persisted) start();
});

start();
