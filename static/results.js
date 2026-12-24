/*
  results.js: shows the evaluations saved in results/.

  results.py does all the counting. This page only draws what it is given, and
  says so plainly when something has not been measured.
*/

const $ = (id) => document.getElementById(id);
const NAMES = { mini: "Our mini model", claude: "Claude", baseline: "Keyword baseline" };
const DRIVERS = ["mini", "claude", "baseline"];
const SETS = { main: "Main instructions", extra: "Extra instructions" };
const NOT_RUN = {
  mini: "Not part of this evaluation",
  claude: "Not part of this evaluation. It needs an API key: python evaluate.py --claude",
  baseline: "Not part of this evaluation",
};

let everything = null;      // every evaluation, for both kinds of rover
let mode = "simulator";     // always starts here, like the control page

// Make an element. Text always goes in as text, never as HTML.
function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

const send = (method, path) =>
  fetch(path, { method, headers: { "X-Rover-Page": "results" } }).then((response) => response.json());

/* ---- the whole page --------------------------------------------------------- */

async function start() {
  try {
    everything = (await send("GET", "/api/results")).results;
    showMode();
  } catch {
    warn("This page has lost touch with python app.py. Start it again, then reload.");
  }
}

function warn(text) {
  $("warning").textContent = text;
  $("warning").hidden = !text;
}

function showMode() {
  for (const button of $("mode-switch").children) {
    button.setAttribute("aria-pressed", button.dataset.mode === mode);
  }
  const { runs, unreadable } = everything[mode];
  warn(unreadable.map(({ file, reason }) => `${file} is not shown: ${reason}.`).join("\n"));

  $("run").hidden = !runs.length;
  $("run").replaceChildren(...runs.map((run, index) => {
    const option = make("option", "", `${SETS[run.set] ?? run.set} · ${when(run)}`);
    option.value = index;
    return option;
  }));

  $("empty").hidden = Boolean(runs.length);
  $("results").hidden = !runs.length;
  if (runs.length) return showRun(runs[0]);

  const simulated = mode === "simulator";
  $("empty-title").textContent = simulated ? "No simulator results yet" : "No real-rover results";
  $("empty-text").textContent = simulated
    ? "Run the experiment in a terminal, then reload this page:"
    : "Nothing has been measured on the real rover. evaluate.py only drives the simulator, "
      + "and simulator results are never shown here.";
  $("empty-command").hidden = !simulated;
  $("empty-command").textContent = "python evaluate.py";
}

function when({ started }) {
  return new Date(started).toLocaleString("en-GB", {
    day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

function showRun(run) {
  for (const driver of DRIVERS) showTotal(driver, run.totals[driver]);
  for (const driver of ["mini", "claude"]) $(`${driver}-name`).textContent = run.models[driver] ?? "";
  $("table-title").textContent = `${SETS[run.set] ?? run.set}: ${run.instructions.length}`;
  $("method-set").textContent = run.set === "extra"
    ? "These extra instructions were written before the mini model's training sentences were. "
      + "None of their wordings may be used for training."
    : "These are the project's main instructions. None of their wordings may be used to train the mini model.";
  showChart(run);
  $("instructions").replaceChildren(...run.instructions.map(showInstruction));

  $("download").href = `/results/${mode}/${run.file}`;
  $("method-mode").textContent = mode === "simulator"
    ? "The simulator moves exactly as told and has no distance sensor. So this tests how well "
      + "instructions are understood, not how well a real rover drives."
    : "These tries were made on the real rover.";

  const notes = everything[mode].unreadable.map(({ file, reason }) => `${file} is not shown: ${reason}.`);
  if (run.done < run.planned) {
    notes.push(`This evaluation stopped early: ${run.done} of ${run.planned} tries were made.`);
  }
  warn(notes.join("\n"));
}

/* ---- the scores and the chart ------------------------------------------------- */

const outOf = ({ passed, scored }) => `${passed} / ${scored}`;

function showTotal(driver, total) {
  const value = $(`${driver}-value`);
  const caption = $(`${driver}-caption`);
  const scored = total?.scored > 0;
  value.textContent = scored ? outOf(total) : total ? "Not scored" : "Not run yet";
  value.classList.toggle("is-empty", !scored);
  const parts = [];
  if (scored) parts.push(`${Math.round(100 * total.passed / total.scored)}% of tries passed`);
  if (!total) parts.push(NOT_RUN[driver]);
  if (total?.errors) parts.push(`${total.errors} could not reach Claude, so not scored`);
  caption.textContent = parts.join(". ");
}

function showChart({ groups, totals }) {
  const drivers = DRIVERS.filter((driver) => totals[driver]);
  $("legend").replaceChildren(...drivers.map((driver) => {
    const item = make("span", "", NAMES[driver]);
    item.prepend(make("i", `is-${driver}-colour`));
    return item;
  }));
  $("chart").replaceChildren(...Object.entries(groups).map(([name, scores]) => {
    const group = make("div", "chart-group");
    const bars = make("div", "bars");
    for (const driver of drivers) {
      const one = scores[driver];
      const share = one.scored ? one.passed / one.scored : 0;
      const bar = make("div", "bar");
      bar.title = `${NAMES[driver]}, ${name}: ${one.passed} of ${one.scored} tries passed`;
      const fill = make("i", `is-${driver}-colour`);
      fill.style.width = `${100 * share}%`;
      bar.append(fill, make("span", "", one.scored ? outOf(one) : "Not scored"));
      bars.append(bar);
    }
    group.append(make("span", "", name[0].toUpperCase() + name.slice(1)), bars);
    return group;
  }));
}

/* ---- every instruction, and every try -------------------------------------------- */

function showInstruction({ id, group, say, expected, tries }) {
  const row = make("summary", "row");
  row.append(make("span", "number", id), make("span", "say", say), make("span", "type", group));
  for (const driver of DRIVERS) {
    const scored = tries.filter((one) => one.driver === driver && one.result !== "error");
    const passed = scored.filter((one) => one.result === "pass").length;
    const score = make("span", scored.length ? "score" : "score is-empty", scored.length ? `${passed} / ${scored.length}` : "–");
    score.setAttribute("aria-label", scored.length
      ? `${NAMES[driver]}: ${passed} of ${scored.length} passed` : `${NAMES[driver]}: not run`);
    row.append(score);
  }

  const body = make("div", "tries");
  body.append(make("p", "", `Expected: ${expected}`), ...tries.map(showTry));
  const details = make("details");
  details.append(row, body);
  return details;
}

function showTry(one) {
  const entry = make("div", `entry is-${one.result}`);
  const list = make("dl");
  const add = (name, text) => list.append(make("dt", "", name), make("dd", "", text));
  add("Result", `${{ pass: "Passed", fail: "Failed", error: "Not scored" }[one.result]}. ${one.reason}`);
  if (one.tool_calls) add("Asked for", one.tool_calls);
  add("Did", one.did || "Nothing moved");
  if (one.reply) add("Said", one.reply);
  entry.append(make("p", "", `${NAMES[one.driver]}, try ${one.try}`), list);
  return entry;
}

/* ---- buttons ------------------------------------------------------------------------ */

$("mode-switch").addEventListener("click", (event) => {
  const wanted = event.target.closest("button")?.dataset.mode;
  if (!wanted || !everything) return;
  mode = wanted;
  showMode();
});
$("run").addEventListener("change", (event) => showRun(everything[mode].runs[event.target.value]));

$("stop").addEventListener("click", async () => {
  try {
    const answer = await send("POST", "/api/stop");
    $("page-status").lastElementChild.textContent = answer.ok ? "Stop sent" : "Stop failed";
    if (!answer.ok) warn("STOP may not have reached the rover. Switch the hub off: hold its green button until the light goes out.");
  } catch {
    warn("STOP did not work, because python app.py is not running. If the rover is moving, hold its green button until the light goes out.");
  }
});

start();
