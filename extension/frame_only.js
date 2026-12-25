// Helmet Motion: loaded before inject.js on origins that are only known as a game's iframe inside
// an enabled site. There the shim works in iframes alone (driven by the page that embeds them);
// opened as a page of its own, such an origin was never enabled, so inject.js does nothing.
window.__helmetMotionFrameOnly = true;
