// The page's few icons, as SVG text. They take the color of the text around them.
// Icons of projects and courses are in projects.js.

const svg = (inside, size = 12, width = 1.2) =>
  `<svg class="ic" aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" fill="none" stroke="currentColor" stroke-width="${width}">${inside}</svg>`;

const ring = `<circle cx="6" cy="6" r="4.4"/>`;
// The reading marks: empty circle, filled bookmark, half circle, quarter circle, filled circle.
export const MARKS = {
  unread: svg(ring),
  queued: svg(`<path d="M3 2h6v8.2L6 7.8l-3 2.4z" fill="currentColor" stroke-linejoin="round"/>`),
  reading: svg(ring + `<path d="M6 1.6a4.4 4.4 0 0 0 0 8.8z" fill="currentColor"/>`),
  skimmed: svg(ring + `<path d="M6 6V1.6A4.4 4.4 0 0 1 10.4 6z" fill="currentColor"/>`),
  read: svg(`<circle cx="6" cy="6" r="4.4" fill="currentColor"/>`),
};

export const ICONS = {
  search: svg(`<circle cx="5.2" cy="5.2" r="3.5"/><path d="M7.9 7.9 10.6 10.6" stroke-linecap="round"/>`, 12, 1.1),
  // `on` fills the side that is showing.
  side: (on) => svg(`${on ? `<rect x="2" y="3" width="4" height="10" fill="currentColor" stroke="none"/>` : ""}<rect x="1.8" y="2.8" width="12.4" height="10.4" rx="1.6"/><path d="M6 2.8v10.4"/>`, 16, 1.1),
  detail: (on) => svg(`${on ? `<rect x="10" y="3" width="4" height="10" fill="currentColor" stroke="none"/>` : ""}<rect x="1.8" y="2.8" width="12.4" height="10.4" rx="1.6"/><path d="M10 2.8v10.4"/>`, 16, 1.1),
  lines: svg(`<path d="M2.5 4.5h11M2.5 8h11M2.5 11.5h11" stroke-linecap="round"/>`, 16, 1.3),
  down: svg(`<path d="M3 4.8 6 7.6l3-2.8" stroke-linecap="round" stroke-linejoin="round"/>`),
  right: svg(`<path d="M4.6 3 7.4 6 4.6 9" stroke-linecap="round" stroke-linejoin="round"/>`),
  check: svg(`<path d="M2.6 6.4 5 8.8l4.4-5.4" stroke-linecap="round" stroke-linejoin="round"/>`),
  plus: svg(`<path d="M6 2.5v7M2.5 6h7" stroke-linecap="round"/>`),
  asc: svg(`<path d="M3 7.6 6 4.4l3 3.2z" fill="currentColor" stroke="none"/>`),
  desc: svg(`<path d="M3 4.4h6L6 7.6z" fill="currentColor" stroke="none"/>`),
};
