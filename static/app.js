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
let held = null;            // the drive button or arrow key being held, if any
let lastCommand = null;     // the log entry for the model's newest command
let answered = null;        // the id of the last move you approved or refused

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
  if (askedAs === pageId) setTimeout(poll, latest?.doing || held ? 80 : 400);
}

/* ---- buttons -------------------------------------------------------------- */

async function press(path, body) {
  try {
    const answer = await send("POST", path, body);
    if (answer.taken_over) return showTakenOver();
    if (answer.help) showHelp(answer.help);
    if (answer.danger) showStopFailed(answer.message);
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

$("mode-switch").addEventListener("click", (event) => {
  const mode = event.target.closest("button")?.dataset.mode;
  if (!mode || mode === latest?.mode) return;
  if (shownNotice !== "moving") hideNotice();
  press("/api/mode", { mode });
});
$("reset-path").addEventListener("click", () => press("/api/reset-path"));

/* ---- the language model ----------------------------------------------------- */

async function sendInstruction() {
  const box = $("instruction");
  if ($("send").disabled || !box.value.trim()) return;
  box.blur();                                 // so the space bar is STOP again
  setDoing("your instruction");
  const answer = await press("/api/instruct", { text: box.value });
  if (!answer?.ok) return;                    // keep the words, to try again
  box.value = "";
  hideNotice();
}
$("send").addEventListener("click", sendInstruction);
$("instruction").addEventListener("input", () => showInstruction(latest));
$("instruction").addEventListener("keydown", (event) => {
  // Enter sends. Shift+Enter makes a new line. isComposing is for typing accents.
  if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
  event.preventDefault();
  sendInstruction();
});

function answerQuestion(allowed) {
  if (!latest?.question) return;
  answered = latest.question.id;
  showInstruction(latest);
  press("/api/answer", { id: answered, allowed });
}
$("approve").addEventListener("click", () => answerQuestion(true));
$("refuse").addEventListener("click", () => answerQuestion(false));

$("approve-moves").addEventListener("change", (event) => {
  press("/api/approve-moves", { on: event.target.checked });
});
// The space bar is STOP, so Enter ticks and unticks this box instead.
$("approve-moves").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.repeat) event.target.click();
});

async function stop() {
  letGo();
  try {
    const answer = await send("POST", "/api/stop");
    if (answer.danger) showStopFailed(answer.message);
  } catch {
    showServerGone();
  }
}
$("stop").addEventListener("click", stop);

// Grey out the buttons at once, without waiting for the next status report.
function setDoing(doing) {
  if (!latest) return;
  latest.doing = doing;
  showConnection(latest);
}

/* ---- hold to drive --------------------------------------------------------- */

// The page only says "this is being held" and "it was let go". Python decides
// how far the rover may go, and stops it by itself if we go quiet.

function startHolding(button) {
  if (held || button.disabled) return;
  held = { button, press: crypto.randomUUID() };
  button.classList.add("is-held");
  press("/api/hold", { press: held.press, direction: button.dataset.direction });
}

function letGo() {
  if (!held) return;
  const { button, press: id } = held;
  held = null;
  button.classList.remove("is-held");
  send("POST", "/api/release", { press: id }).catch(showServerGone);
}

const keys = [...document.querySelectorAll(".key")];
for (const key of keys) {
  key.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    key.setPointerCapture(event.pointerId); // so we hear the release anywhere
    startHolding(key);
  });
  key.addEventListener("pointerup", letGo);
  key.addEventListener("pointercancel", letGo);
  key.addEventListener("lostpointercapture", letGo);
  key.addEventListener("contextmenu", (event) => event.preventDefault());
}

const ARROWS = { ArrowUp: "forward", ArrowDown: "backward", ArrowLeft: "left", ArrowRight: "right" };

const isTyping = (target) => target.matches?.("textarea, select, input:not([type=checkbox])");

window.addEventListener("keydown", (event) => {
  if (isTyping(event.target)) return;

  if (event.key === " ") {
    event.preventDefault();         // no scrolling, and no pressing a button
    if (!event.repeat) stop();
    return;
  }

  const direction = ARROWS[event.key];
  if (!direction || event.metaKey || event.ctrlKey || event.altKey) return;
  if (event.target.closest?.("#log")) return; // arrow keys scroll the log there
  const button = keys.find((key) => key.dataset.direction === direction);
  if (button.disabled) return;
  event.preventDefault();
  if (event.repeat || held) return;
  startHolding(button);
  if (held) held.key = event.key;
});

window.addEventListener("keyup", (event) => {
  if (event.key === " " && !isTyping(event.target)) event.preventDefault();
  if (held?.key === event.key) letGo();
});

// If the page loses focus we would never hear the key come up, so let go now.
window.addEventListener("blur", letGo);
document.addEventListener("visibilitychange", () => { if (document.hidden) letGo(); });

/* ---- calibration ----------------------------------------------------------- */

const CALIBRATION_STEPS = {
  direction: {
    title: "Which way is forward?",
    text: "Put the rover on the floor with half a metre clear in front and behind. It will try to go forward 10 cm. The front is the end with the distance sensor, as in the picture.",
    test: "Drive the test",
  },
  distance: {
    title: "How far does it go?",
    text: "Mark where the front of the rover is. It will try to go forward 30 cm. Then measure how far it really went.",
    test: "Drive 30 cm",
  },
  turn: {
    title: "How far does it turn?",
    text: "Line the rover up with a straight edge, such as a floorboard. It will try to turn right by half a turn.",
    test: "Turn right 180°",
  },
  finished: {
    title: "Save these settings?",
    text: "They are already in use, so you can check them first.",
  },
};
let shownStep = null;

$("calibrate").addEventListener("click", () => press("/api/calibration/open"));
$("calibration-close").addEventListener("click", () => press("/api/calibration/close"));
$("calibration-test").addEventListener("click", () => {
  setDoing("calibrating");
  calibrate("test");
});
$("calibration-save").addEventListener("click", () => calibrate("save"));
$("ask-distance").addEventListener("submit", (event) => {
  event.preventDefault();
  calibrate("answer", { amount: $("measured-cm").valueAsNumber });
});
$("calibration").addEventListener("click", (event) => {
  const { saw, repeat } = event.target.dataset;
  if (repeat) calibrate("repeat", { step: repeat });
  if (saw) calibrate("answer", { saw, amount: $("measured-degrees").valueAsNumber });
});

async function calibrate(action, body) {
  const answer = await press(`/api/calibration/${action}`, body);
  // Explain an answer the server could not use.
  if (answer && !answer.ok) $("calibration-message").textContent = answer.message;
}

function showCalibration({ calibration, doing }) {
  $("calibration").hidden = !calibration;
  if (!calibration) {
    shownStep = null;
    return;
  }
  const { step, tested, message } = calibration;
  const words = CALIBRATION_STEPS[step];
  const now = `${step} ${tested} ${message}`;
  if (now !== shownStep) {
    // Only when something changed, so an explanation is not wiped at once.
    $("calibration-message").textContent = message;
    if (step !== shownStep?.split(" ")[0]) {
      $("measured-cm").value = "";
      $("measured-degrees").value = "";
    }
    shownStep = now;
  }
  $("calibration-step").textContent = step === "finished" ? "Finished" : `Step ${calibration.number} of 3`;
  $("calibration-title").textContent = words.title;
  $("calibration-text").textContent = words.text;
  $("calibration-test").hidden = !words.test;
  $("calibration-test").textContent = tested ? "Do it again" : words.test ?? "";
  $("ask-direction").hidden = !(step === "direction" && tested);
  $("ask-distance").hidden = !(step === "distance" && tested);
  $("ask-turn").hidden = !(step === "turn" && tested);
  $("ask-save").hidden = step !== "finished";

  $("setting-cm").textContent = `${calibration.cm_per_wheel_turn} cm`;
  $("setting-degrees").textContent = `${calibration.degrees_per_wheel_turn}°`;
  $("setting-left").textContent = `Motor ${calibration.left_motor}`;
  $("setting-reversed").textContent =
    [calibration.reverse_a && "A", calibration.reverse_b && "B"].filter(Boolean).join(" and ") || "None";

  for (const button of $("calibration").querySelectorAll("button")) button.disabled = Boolean(doing);
}

/* ---- scoring the rover by hand -------------------------------------------- */

const OPPOSITE = { forward: "backward", backward: "forward", right: "left", left: "right" };
const SCORES = { pass: "Pass", fail: "Fail", void: "Not counted" };
let shownMeasuring = null;

$("score").addEventListener("click", async () => {
  const answer = await press("/api/measure/open");
  if (answer && !answer.ok) {
    showNotice("score", { kind: "Scoring", title: "Not ready to score yet", reason: answer.message, steps: [] });
  }
});
$("measuring-close").addEventListener("click", () => measure("close"));
$("measuring-approve").addEventListener("click", () => answerQuestion(true));
$("measuring-refuse").addEventListener("click", () => answerQuestion(false));
$("measuring-setup").addEventListener("submit", (event) => {
  event.preventDefault();
  measure("begin", { set: $("measuring-set").value, repeats: Number($("measuring-repeats").value) });
});
$("measuring-void").addEventListener("submit", (event) => {
  event.preventDefault();
  measure("do-not-count", { reason: $("measuring-reason").value });
});
$("measuring").addEventListener("click", (event) => {
  const { measure: action, saw, file } = event.target.dataset;
  if (action) measure(action);
  if (saw) measure("measured", { saw, amount: $("measuring-amount").valueAsNumber });
  if (file) measure("carry-on", { file });
});

async function measure(action, body) {
  const answer = await press(`/api/measure/${action}`, body);
  // Explain an answer the server could not use.
  if (answer) $("measuring-message").textContent = answer.ok ? "" : answer.message;
}

// "forward 30" and "cm" become "forward 30 cm"
const withUnit = (text, unit) => (unit === "cm" ? `${text} cm` : `${text}°`);

function measuringWords({ step, practice, instruction, moves, problem, scored }, question) {
  const say = instruction ? `“${instruction.say}”` : "";
  const last = moves.at(-1);
  switch (step) {
    case "setup": return practice
      ? ["Practise scoring", "This is the simulator, so nothing is saved. It is a safe way to learn the steps. To save results, connect the real rover."]
      : ["Score the real rover", "You need clear floor, a tape measure and something to measure angles with. Mark a start spot with tape, and an arrow for the way the rover should face."];
    case "ready": return [say, "Put the rover on its start mark, facing the arrow. Then press Go."];
    case "driving": return [say, question
      ? "Mark where the rover is now, and check the floor is clear. Then approve the move."
      : "Wait for the rover."];
    case "measure": return [say, `It was asked for: ${withUnit(last.asked, last.unit)}. Measure from where it was just before this move, not from the start mark.`];
    case "check": return [say, "Check what you measured. You will see the score after you save it."];
    case "stopped": return ["This try ended early", problem];
    case "scored": return [SCORES[scored.result], scored.reason
      + (scored.result === "void" ? ". This instruction will come round again." : ".")];
    default: return ["All done", practice ? "That was practice, so nothing was saved." : "Every try is saved."];
  }
}

function showMeasuring({ measuring, question, doing, mode, connection }) {
  $("score").textContent = mode === "real" ? "Score the rover" : "Practise scoring";
  $("score").disabled = connection !== "connected" || Boolean(doing || measuring || latest.calibration);
  $("measuring").hidden = !measuring;
  if (!measuring) {
    shownMeasuring = null;
    return;
  }
  const { step, practice, done, planned, moves, reply, unfinished } = measuring;
  const now = JSON.stringify([measuring, question?.id, question?.id === answered, doing]);
  if (now === shownMeasuring) return; // so nothing you are typing or pressing is disturbed
  const isNewStep = shownMeasuring === null || JSON.parse(shownMeasuring)[0].step !== step;
  shownMeasuring = now;

  const [title, text] = measuringWords(measuring, question);
  $("measuring-kind").textContent = practice ? "Practice scoring" : "Scoring the real rover";
  $("measuring-progress").textContent = step === "setup" ? "Choose a run" : `${done} of ${planned} done`;
  $("measuring-title").textContent = title;
  $("measuring-text").textContent = text;
  $("measuring-reply").textContent = ["check", "stopped"].includes(step) && reply ? `The model said: ${reply}` : "";

  for (const part of $("measuring").querySelectorAll("[data-step]")) {
    part.hidden = !part.dataset.step.split(" ").includes(step);
  }
  $("measuring-question").hidden = !(step === "driving" && question);
  if (question) {
    $("measuring-command").textContent = question.command;
    $("measuring-words").textContent = question.words;
    for (const id of ["measuring-approve", "measuring-refuse"]) $(id).disabled = question.id === answered;
  }

  if (isNewStep) {
    $("measuring-message").textContent = "";
    $("measuring-amount").value = "";
    $("measuring-reason").value = "";
  }
  if (step === "measure") {
    const { way, unit } = moves.at(-1);
    const verb = unit === "cm" ? "It went" : "It turned";
    $("measuring-ask").textContent = unit === "cm" ? "How far did it really go?" : "How far did it really turn?";
    $("measuring-unit").textContent = unit;
    $("measuring-same").textContent = `${verb} ${way}`;
    $("measuring-same").dataset.saw = way;
    $("measuring-opposite").textContent = `${verb} ${OPPOSITE[way]}`;
    $("measuring-opposite").dataset.saw = OPPOSITE[way];
    if (isNewStep) $("measuring-amount").focus();
  }

  $("measuring-moves").hidden = !moves.length || !["measure", "check", "stopped", "scored"].includes(step);
  $("measuring-moves").tBodies[0].replaceChildren(...moves.map((move) => {
    const row = document.createElement("tr");
    for (const words of [move.asked, move.measured]) {
      row.insertCell().textContent = words ? withUnit(words, move.unit) : "–";
    }
    return row;
  }));
  $("measuring-unfinished").replaceChildren(...unfinished.map((run) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "button";
    button.dataset.file = run.file;
    const day = new Date(run.started).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
    button.textContent = `Carry on: ${run.set}, ${day}, ${run.done} of ${run.planned} done`;
    return button;
  }));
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
  showCalibration(status);
  showMeasuring(status);
  drawMap(status);

  if (status.may_be_moving) showMayBeMoving();
  else if (shownNotice === "moving") hideNotice();
}

function setStatus(id, text, look) {
  $(id).className = look ? `status ${look}` : "status";
  $(id).lastElementChild.textContent = text;
}

function showConnection({ mode, connection, doing, calibration, calibrated }) {
  const connected = connection === "connected";
  const connecting = doing === "connecting";

  setStatus("mode-status", MODE_NAMES[mode], "is-on");
  if (connecting) setStatus("connection-status", "Connecting", "is-busy");
  else setStatus("connection-status", CONNECTION_NAMES[connection],
    { connected: "is-on", lost: "is-error" }[connection]);

  for (const button of $("mode-switch").children) {
    button.setAttribute("aria-pressed", button.dataset.mode === mode);
    button.disabled = Boolean(doing);
  }
  $("connect").disabled = connected || Boolean(doing);
  $("disconnect").disabled = !connected || Boolean(doing);
  $("blink").disabled = !connected || Boolean(doing);
  $("reset-path").disabled = Boolean(doing);

  // Never disable a button while it is held, or we would miss the release.
  const canDrive = connected && !calibration && !doing;
  for (const key of keys) key.disabled = !canDrive && held?.button !== key;
  const canCalibrate = mode === "real" && connected;
  $("calibrate").hidden = !canCalibrate;
  $("calibrate").disabled = Boolean(doing || calibration);
  $("calibrate").textContent = calibrated ? "Calibrate" : "Calibrate first";
  $("manual-status").hidden = canCalibrate;
  $("manual-status").textContent = connected ? "Space = STOP" : "Connect first";

  showInstruction(latest);
  $("map-title").textContent = mode === "real" ? "Estimated path" : "Map · from above";
  $("log-status").textContent = MODE_NAMES[mode];
}

function showInstruction(status) {
  if (!status) return;
  const { connection, doing, calibration, measuring, question, moving, model, approve_moves } = status;
  const connected = connection === "connected";
  const following = doing === "your instruction";
  const waiting = following && Boolean(question);
  const ready = connected && !doing && !calibration && !measuring;

  // The box is off while the rover follows a plan, so the space bar means STOP.
  $("instruction").disabled = !ready;
  $("send").disabled = !ready || !$("instruction").value.trim();
  $("approve-moves").checked = approve_moves;

  $("send-row").hidden = waiting;
  $("question-row").hidden = !waiting;
  if (waiting) {
    $("question-command").textContent = question.command;
    $("question-words").textContent = question.words;
    for (const id of ["approve", "refuse"]) $(id).disabled = question.id === answered;
  }

  const text = !connected ? "Connect first"
    : waiting ? "Waiting for you"
    : following ? (moving ? "Driving" : "Thinking")
    : calibration ? "Calibrating" : measuring ? "Scoring" : model;
  if ($("instruction-status").textContent !== text) $("instruction-status").textContent = text;
  $("instruction-status").classList.toggle("is-muted", !connected);
}

function setValue(id, text, isEmpty) {
  $(id).textContent = text;
  $(id).classList.toggle("is-empty", isEmpty);
}

function showReadings({ mode, connection, battery, devices, distance }) {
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
  $("distance-status").textContent = distance.cm === null ? "" : "Live";
  if (!connected) {
    setValue("distance-value", "Unknown", true);
    $("distance-caption").textContent = "Connect to look for a sensor";
  } else if (!distance.attached) {
    setValue("distance-value", "Not attached", true);
    $("distance-caption").textContent = mode === "simulator"
      ? "The simulator has no sensor" : "No distance sensor found";
  } else if (distance.cm === null) {
    setValue("distance-value", "Waiting", true);
    $("distance-caption").textContent = "No reading from the sensor yet";
  } else {
    setValue("distance-value", distance.far ? "25+ cm" : `${distance.cm} cm`, false);
    $("distance-caption").textContent = distance.far ? "Nothing near. It sees about 25 cm"
      : distance.too_close ? "Too close to go forward" : "Roughly, to whatever is ahead";
  }

  // Ports A to D
  for (const port of ["A", "B", "C", "D"]) {
    const name = devices ? devices[port] : undefined;
    $(`device-${port}`).textContent = name ?? (devices ? "Not attached" : "Unknown");
    $(`device-${port}`).classList.toggle("is-empty", !name);
    $(`picture-${port}`).classList.toggle("is-attached", Boolean(name));
  }
  const attached = devices ? Object.values(devices).filter(Boolean).length : 0;
  $("devices-status").textContent = devices ? `${attached} attached` : "";
}

// Keep the newest line in view, unless you have scrolled up to read.
let followLog = true;
let logTop = 0;
function scrollLog() {
  if (followLog) $("log").scrollTop = $("log").scrollHeight;
}
$("log").addEventListener("scroll", () => {
  const box = $("log");
  const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  if (nearBottom) followLog = true;
  else if (box.scrollTop < logTop) followLog = false; // only you scroll upward
  logTop = box.scrollTop;
});
new ResizeObserver(scrollLog).observe($("log"));

function showLog({ log }) {
  if (!log.length) return;
  $("log-empty").hidden = true;
  const box = $("log");

  for (const entry of log) {
    lastEntry = entry.id;
    const text = document.createElement("p");
    text.textContent = entry.text;
    if (entry.kind === "result" && lastCommand) { // goes under its own command
      text.className = entry.failed ? "result is-failed" : "result";
      lastCommand.append(text);
      continue;
    }
    const rover = entry.mode === "real" ? "rover" : "simulator";
    const label = document.createElement("p");
    label.textContent = { manual: `manual → ${rover}`, command: `model → ${rover}` }[entry.kind] ?? entry.kind;
    const item = document.createElement("div");
    item.className = `entry is-${entry.kind}`;
    item.append(label, text);
    box.append(item);
    if (entry.kind === "command") lastCommand = item;
  }
  scrollLog();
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
  showNotice("help", { error: true, kind: "Connection problem", ...help });
}

function showStopFailed(reason) {
  showNotice("stop-failed", {
    error: true,
    kind: "Stop failed",
    title: "STOP may not have reached the rover",
    reason,
    steps: ["Switch the hub off now: hold its green button until the light goes out."],
  });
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
  held = null;
  send("POST", "/api/bye", undefined, { keepalive: true }).catch(() => {});
});

// The Back button can bring back a page that has already said goodbye.
window.addEventListener("pageshow", (event) => {
  if (event.persisted) start();
});

start();
