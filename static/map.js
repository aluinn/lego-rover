/*
  map.js: draws the rover and its path from above on a faint grid.

  It only draws what the server reports. It never works out a position itself.
  At normal zoom, 1 cm in the real world is 4 pixels here. If the path gets too
  big for the panel, the map zooms out to fit.
*/

const PIXELS_PER_CM = 4;
const ROOM_AROUND = 20 * PIXELS_PER_CM; // space to leave around the path

const mapBox = document.getElementById("map");
const mapSvg = document.getElementById("map-svg");

// The rover is drawn around 0,0 and facing up. Then we move and turn the group.
mapSvg.innerHTML = `
  <defs>
    <pattern id="grid" patternUnits="userSpaceOnUse"><path class="map-grid" fill="none"/></pattern>
  </defs>
  <rect id="map-background" fill="url(#grid)"/>
  <path class="map-start" d="M0 -10V10M-10 0H10"/>
  <polyline class="map-path" id="map-path"/>
  <g id="map-rover">
    <rect class="map-wheel" x="-29" y="-15" width="7" height="30"/>
    <rect class="map-wheel" x="22" y="-15" width="7" height="30"/>
    <rect class="map-body" x="-20" y="-28" width="40" height="56"/>
    <path class="map-heading" d="M0 -28V-46M-5 -40 0 -46 5 -40" fill="none"/>
    <circle class="map-light" id="map-light" r="5"/>
  </g>`;

const mapGrid = document.getElementById("grid");
const mapBackground = document.getElementById("map-background");
const mapPath = document.getElementById("map-path");
const mapRover = document.getElementById("map-rover");
const mapLight = document.getElementById("map-light");
const mapPose = document.getElementById("map-pose");
const mapScale = document.getElementById("map-scale");
const mapWarning = document.getElementById("map-warning");

let mapPoints = [[0, 0]];   // everything that must fit, in map units

// Up the screen is a smaller number, so y is turned over.
const toMap = (x, y) => [x * PIXELS_PER_CM, -y * PIXELS_PER_CM];

// Keep a value between two others.
const between = (low, value, high) => Math.min(Math.max(value, low), high);

// Choose the part of the world to show. The start is in the middle until the
// path gets near an edge. Then the map slides, only as far as it needs to.
function fitMap() {
  const width = mapBox.clientWidth;
  const height = mapBox.clientHeight;
  if (!width || !height) return;

  const xs = mapPoints.map((point) => point[0]);
  const ys = mapPoints.map((point) => point[1]);
  const left = Math.min(...xs) - ROOM_AROUND;
  const right = Math.max(...xs) + ROOM_AROUND;
  const top = Math.min(...ys) - ROOM_AROUND;
  const bottom = Math.max(...ys) + ROOM_AROUND;

  const zoom = Math.max(1, (right - left) / width, (bottom - top) / height);
  const halfWidth = (width * zoom) / 2;
  const halfHeight = (height * zoom) / 2;
  const x = Math.round(between(right - halfWidth, 0, left + halfWidth) - halfWidth);
  const y = Math.round(between(bottom - halfHeight, 0, top + halfHeight) - halfHeight);
  mapSvg.setAttribute("viewBox", `${x} ${y} ${width * zoom} ${height * zoom}`);
  mapSvg.style.setProperty("--zoom", zoom);
  for (const [name, value] of Object.entries({ x, y, width: width * zoom, height: height * zoom })) {
    mapBackground.setAttribute(name, value);
  }

  // Bigger squares when zoomed out, so the grid stays faint.
  const squareCm = zoom > 2.5 ? 50 : 10;
  const square = squareCm * PIXELS_PER_CM;
  mapGrid.setAttribute("width", square);
  mapGrid.setAttribute("height", square);
  const half = zoom / 2;
  mapGrid.firstElementChild.setAttribute("d", `M${half} 0V${square}M0 ${half}H${square}`);
  mapScale.textContent = `1 square = ${squareCm} cm`;
}
new ResizeObserver(fitMap).observe(mapBox);

// Called by app.js with each status report.
function drawMap(status) {
  const connected = status.connection === "connected";
  mapRover.style.display = connected ? "" : "none";
  mapLight.classList.toggle("is-on", Boolean(status.light_on));

  const here = toMap(status.x, status.y);
  mapPoints = [...status.path.map(([x, y]) => toMap(x, y)), here];
  mapPath.setAttribute("points", mapPoints.map((point) => point.join(",")).join(" "));
  mapRover.setAttribute("transform", `translate(${here}) rotate(${status.heading})`);
  fitMap();

  mapPose.textContent = connected
    ? `x ${Math.round(status.x)} cm · y ${Math.round(status.y)} cm · ${Math.round(status.heading) % 360}°`
    : "";

  if (!status.position_known) mapWarning.textContent = "Position lost · reset the path";
  else if (status.mode === "real" && !status.calibrated) mapWarning.textContent = "Not calibrated";
  else mapWarning.textContent = "";
}
