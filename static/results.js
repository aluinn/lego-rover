/*
  results.js: shows the evaluations saved in results/.

  results.py does all the counting. This page only draws what it is given, and
  says so plainly when something has not been measured.
*/

const $ = (id) => document.getElementById(id);
const NAMES = { mini: "Our mini model", baseline: "Keyword baseline" };
const DRIVERS = ["mini", "baseline"];
const SETS = { main: "Main instructions", extra: "Extra instructions" };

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
    : "Nothing has been measured on the real rover yet. To start, connect it on the control page and press "
      + "“Score the rover”. Simulator results are never shown here.";
  $("empty-command").hidden = !simulated;
  $("empty-command").textContent = "python -m experiment.evaluate";
}

function when({ started }) {
  return new Date(started).toLocaleString("en-GB", {
    day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

function showRun(run) {
  for (const driver of DRIVERS) showTotal(driver, run.totals[driver]);
  if (mode === "real") {
    // Both are normal when you measure by hand, so they are not warnings.
    if (run.done < run.planned) $("mini-caption").textContent += `. ${run.done} of ${run.planned} done so far`;
    if (run.void) $("mini-caption").textContent += `. ${run.void} not counted: open an instruction to see why`;
  }
  $("method-repeats").textContent = mode === "simulator"
    ? "Our mini model always gives the same answer to the same words, so its repeated tries always match. "
      + "They do not make its score more certain."
    : "Our mini model always gives the same plan for the same words. Repeated tries show how much the driving varies.";
  $("mini-name").textContent = run.models.mini ?? "";
  $("table-title").textContent = `${SETS[run.set] ?? run.set}: ${run.instructions.length}`;
  $("method-set").textContent = run.set === "extra"
    ? "These extra instructions were written before the mini model's training sentences were. "
      + "None of their wordings may be used for training."
    : "These are the project's main instructions. None of their wordings may be used to train the mini model.";
  showChart(run);
  $("graphs").replaceChildren(...run.graphs.map((graph) => showGraph(run, graph)));
  $("instructions").replaceChildren(...run.instructions.map(showInstruction));

  $("download").href = `/results/${mode}/${run.file}`;
  $("method-mode").textContent = mode === "simulator"
    ? "The simulator moves exactly as told and has no distance sensor. So this tests how well "
      + "instructions are understood, not how well a real rover drives."
    : "A person measured every move. A try passes if the plan was right, each distance was within 2 cm or 10%, "
      + "and each turn was within 5° or 10%, whichever is larger. The score is only shown after saving. "
      + `The model's plan was right in ${run.plans_right} of ${run.done} tries.`;

  const notes = everything[mode].unreadable.map(({ file, reason }) => `${file} is not shown: ${reason}.`);
  if (run.done < run.planned && mode === "simulator") {
    notes.push(`This run is not finished: ${run.done} of ${run.planned} tries were made.`);
  }
  warn(notes.join("\n"));
}

/* ---- the scores and the chart ------------------------------------------------- */

const outOf = ({ passed, scored }) => `${passed} / ${scored}`;

function showTotal(driver, total) {
  const value = $(`${driver}-value`);
  value.textContent = total?.scored ? outOf(total) : "Not run yet";
  value.classList.toggle("is-empty", !total?.scored);
  $(`${driver}-caption`).textContent = total?.scored
    ? `${Math.round(100 * total.passed / total.scored)}% of tries passed`
    : "Not part of this evaluation";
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
      if (!one.scored) continue; // it stopped early, before this type
      const bar = make("div", "bar");
      bar.title = `${NAMES[driver]}, ${name}: ${one.passed} of ${one.scored} tries passed`;
      const fill = make("i", `is-${driver}-colour`);
      fill.style.width = `${100 * one.passed / one.scored}%`;
      bar.append(fill, make("span", "", outOf(one)));
      bars.append(bar);
    }
    group.append(make("span", "", name[0].toUpperCase() + name.slice(1)), bars);
    return group;
  }));
}

/* ---- graphs to download ------------------------------------------------------------ */

function showGraph(run, { name, title, caption }) {
  const address = `/graphs/${mode}/${run.file.replace(/\.csv$/, "")}/${name}`;
  const picture = make("img");
  Object.assign(picture, { src: `${address}.png`, alt: caption, loading: "lazy", width: 1890, height: 1050 });
  const link = (text, href) => Object.assign(make("a", "", text), { href, download: "" });
  const links = make("p", "graph-links");
  links.append(link("Graph (PNG)", `${address}.png?save`), link("Numbers (CSV)", `${address}.csv`));
  const words = make("figcaption");
  words.append(make("h2", "", title), make("p", "", caption), links);
  const figure = make("figure", "graph");
  figure.append(picture, words);
  return figure;
}

/* ---- every instruction, and every try -------------------------------------------- */

const RESULTS = { pass: "Passed", fail: "Failed", void: "Not counted" };

function showInstruction({ id, group, say, expected, tries }) {
  const row = make("summary", "row");
  row.append(make("span", "number", id), make("span", "say", say), make("span", "type", group));
  for (const driver of DRIVERS) {
    const scored = tries.filter((one) => one.driver === driver && one.result !== "void");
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
  add("Result", `${RESULTS[one.result]}. ${one.reason}`);
  if (one.tool_calls) add("Planned", one.tool_calls);
  if (one.asked) add("Asked", one.asked);     // only the real rover has these two
  if (one.measured) add("Measured", one.measured);
  else add("Did", one.did || "Nothing moved");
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
