/*
  rover.js: draws the Orion rover from above, to scale.

  The sizes were measured from the building instructions. Everything is in LEGO
  studs (1 stud = 0.8 cm). "across" counts from the middle line, so left is
  negative. "back" counts from the tip of the nose, so the tail is at 25.

  map.js uses this for the map. The bottom of this file uses it for the small
  pictures on the page. style.css sets the colours.
*/

const CM_PER_STUD = 0.8;

// The rover turns on the spot around the middle of its tracks: halfway between
// the big wheel (7 studs back) and the small wheel (15 studs back).
const TURNS_AROUND = 11;

const brick = (colour, across, back, width, length) =>
  `<rect class="brick-${colour}" x="${across}" y="${back}" width="${width}" height="${length}"/>`;
const round = (colour, across, back, radius) =>
  `<circle class="brick-${colour}" cx="${across}" cy="${back}" r="${radius}"/>`;

// One track. Its links are 1.5 studs long, with rubber studs on alternate sides.
function track(across) {
  let links = "";
  for (let link = 0; link < 9; link++) {
    const back = 3.8 + link * 1.48;
    links += brick("black", across, back, 4.8, 1.48);
    links += round("orange", across + (link % 2 ? 1.4 : 3.4), back + 0.74, 0.45);
  }
  return links;
}

// From the lowest parts to the highest, because later shapes cover earlier ones.
const ROVER_FROM_ABOVE = `
  <g class="rover" transform="translate(0 ${-TURNS_AROUND})">
    ${track(-7.9)}${track(3.1)}

    ${brick("blue", -3, 14, 6, 10)}
    ${brick("grey", -3, 6, 6, 8)}
    ${brick("white", -2, 6, 4, 16)}
    ${brick("button", -0.5, 10.5, 1, 1)}
    <rect class="rover-light" x="-0.6" y="12.1" width="1.2" height="2.2"/>

    ${brick("grey", -1, 0, 2, 6)}
    ${brick("black", -2, 2, 4, 2)}
    ${brick("white", -1, 2, 2, 2)}
    ${brick("blue", -1, 0, 2, 2)}
    ${brick("orange", -2, 2, 1, 6)}
    ${brick("orange", 1, 2, 1, 6)}

    ${brick("white", 2.2, 12.2, 1.6, 1.6)}
    <path class="rover-cable" d="M3.4 12.8C3.6 10.6 2.6 9.6 1.4 8.6"/>
    ${round("black", 0, 7, 2.24)}
    ${round("dark-grey", 0, 7, 2)}
    ${brick("white", -2, 6, 4, 2)}
    ${brick("orange", -1.9, 5.4, 1.8, 0.6)}
    ${brick("orange", 0.1, 5.4, 1.8, 0.6)}

    ${brick("blue", -5, 16, 4, 6)}
    ${brick("blue", 1, 16, 4, 6)}
    <path class="rover-cells" d="M-3 16V22M3 16V22M-5 19H-1M1 19H5"/>
    ${brick("orange", -1, 16, 2, 6)}
    ${round("white", 0, 23, 2)}
    ${round("orange", 0, 23, 0.5)}
  </g>`;

/* ---- the small pictures on the page --------------------------------------- */

// Where the hub's ports are, seen from above: [across, back].
const PORTS = { A: [-9.6, 7], B: [9.6, 7], C: [-9.6, 13], D: [9.6, 13] };

const label = (text, across, back, name) =>
  `<text class="rover-label" ${name ? `id="${name}"` : ""} x="${across}" y="${back - TURNS_AROUND + 0.8}">${text}</text>`;

for (const picture of document.querySelectorAll("[data-rover]")) {
  if (picture.dataset.rover === "ports") {
    picture.setAttribute("viewBox", "-11 -11.5 22 26");
    picture.innerHTML = ROVER_FROM_ABOVE + Object.entries(PORTS)
      .map(([port, [across, back]]) => label(port, across, back, `picture-${port}`)).join("");
  } else {
    picture.setAttribute("viewBox", "-9 -17.5 18 32");
    picture.innerHTML = `${ROVER_FROM_ABOVE}${label("Front", 0, -5)}
      <path class="rover-arrow" d="M0 -11.6V-14.6M-1.2 -13.4 0 -14.6 1.2 -13.4"/>`;
  }
}
