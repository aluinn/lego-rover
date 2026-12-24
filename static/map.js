/*
  map.js: draws the rover from above on a faint grid.

  It only draws what the server reports. It never works out a position itself.
  1 cm in the real world is 4 pixels here, and one grid square is 10 cm.
*/

const PIXELS_PER_CM = 4;
const SQUARE = 10 * PIXELS_PER_CM;

const mapBox = document.getElementById("map");
const mapSvg = document.getElementById("map-svg");

// The rover is drawn around 0,0 and facing up. Then we move and turn the group.
mapSvg.innerHTML = `
  <defs>
    <pattern id="grid" width="${SQUARE}" height="${SQUARE}" patternUnits="userSpaceOnUse">
      <path class="map-grid" d="M0.5 0V${SQUARE}M0 0.5H${SQUARE}" fill="none"/>
    </pattern>
  </defs>
  <rect id="map-background" fill="url(#grid)"/>
  <path class="map-start" d="M0.5 -10V11M-10 0.5H11"/>
  <g id="map-rover">
    <rect class="map-wheel" x="-29" y="-15" width="7" height="30"/>
    <rect class="map-wheel" x="22" y="-15" width="7" height="30"/>
    <rect class="map-body" x="-20" y="-28" width="40" height="56"/>
    <path class="map-heading" d="M0 -28V-46M-5 -40 0 -46 5 -40" fill="none"/>
    <circle class="map-light" id="map-light" r="5"/>
  </g>`;

const mapBackground = document.getElementById("map-background");
const mapRover = document.getElementById("map-rover");
const mapLight = document.getElementById("map-light");
const mapPose = document.getElementById("map-pose");

// Keep the starting point in the middle, whatever the size of the panel.
function centreMap() {
  const width = mapBox.clientWidth;
  const height = mapBox.clientHeight;
  // Whole pixels keep the thin lines sharp.
  const left = Math.round(width / 2);
  const top = Math.round(height / 2);
  mapSvg.setAttribute("viewBox", `${-left} ${-top} ${width} ${height}`);
  mapBackground.setAttribute("x", -left);
  mapBackground.setAttribute("y", -top);
  mapBackground.setAttribute("width", width);
  mapBackground.setAttribute("height", height);
}
new ResizeObserver(centreMap).observe(mapBox);
centreMap();

// Called by app.js with each status report.
function drawMap(status) {
  const connected = status.connection === "connected";
  const hasPosition = status.x !== undefined;

  // The real rover has no position until driving is built in Phase 2.
  mapRover.style.display = connected && hasPosition ? "" : "none";
  mapLight.classList.toggle("is-on", Boolean(status.light_on));

  if (hasPosition) {
    const x = status.x * PIXELS_PER_CM;
    const y = -status.y * PIXELS_PER_CM; // up the screen is a smaller number
    mapRover.setAttribute("transform", `translate(${x} ${y}) rotate(${status.heading})`);
  }
  mapPose.textContent = connected && hasPosition
    ? `x ${Math.round(status.x)} cm · y ${Math.round(status.y)} cm · ${Math.round(status.heading)}°`
    : "";
}
