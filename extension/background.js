// Helmet Motion: the toolbar button turns the extension on or off for the current site.
//
// Enabled sites get inject.js in the page's own JavaScript world at document_start, so the game
// sees the helmet as a phone's motion sensors from its very first line of code.
//
// Games embedded in a cross-origin iframe (itch.io and most game portals) run on another origin
// than the site the user enabled. When a frame commits inside a tab whose top-level site is
// enabled, its origin is remembered as belonging to that site: it is injected right away (this
// load) and registered for document_start injection from then on. The top frame relays the head
// pose down to such frames with postMessage (see inject.js). Content scripts match by the frame's
// own origin, so such an origin is registered "frame only" (frame_only.js): opened as a page of
// its own, or embedded in a site that is not enabled, the shim stays out of the way.

const SCRIPT_ID = "helmet-motion";
const FRAME_SCRIPT_ID = "helmet-motion-frames";
// Enabled out of the box, so the first test needs no click: Cyber Orb, a tilt maze that reads deviceorientation.
const DEFAULT_ORIGINS = ["https://orb.enclavegames.com"];

async function getState() {
  const { origins = [], frameOrigins = {} } = await chrome.storage.local.get(["origins", "frameOrigins"]);
  return { origins, frameOrigins };   // frameOrigins: { "<top origin>": ["<iframe origin>", ...] }
}

// The iframe origins of enabled sites that are not enabled themselves.
function frameOnlyOrigins({ origins, frameOrigins }) {
  const set = new Set();
  for (const top of origins) for (const o of frameOrigins[top] || []) if (!origins.includes(o)) set.add(o);
  return [...set];
}

async function syncRegistration(state) {
  const ids = [SCRIPT_ID, FRAME_SCRIPT_ID];
  const existing = await chrome.scripting.getRegisteredContentScripts({ ids });
  if (existing.length) await chrome.scripting.unregisterContentScripts({ ids: existing.map((s) => s.id) });
  const common = { runAt: "document_start", world: "MAIN", allFrames: true };
  const scripts = [];
  if (state.origins.length) {
    scripts.push({ ...common, id: SCRIPT_ID, matches: state.origins.map((o) => `${o}/*`), js: ["inject.js"] });
  }
  const frames = frameOnlyOrigins(state);
  if (frames.length) {
    scripts.push({ ...common, id: FRAME_SCRIPT_ID, matches: frames.map((o) => `${o}/*`),
                   js: ["frame_only.js", "inject.js"] });
  }
  if (scripts.length) await chrome.scripting.registerContentScripts(scripts);
}

const originOf = (url) => { try { return new URL(url).origin; } catch (e) { return null; } };

async function showState(tabId, url) {
  const on = (await getState()).origins.includes(originOf(url));
  await chrome.action.setBadgeText({ tabId, text: on ? "ON" : "" });
  await chrome.action.setTitle({ tabId, title: on ? "Helmet Motion: ON for this site (click to turn off)"
                                                  : "Helmet Motion: click to enable on this site" });
}

async function toggle(tab) {
  const origin = originOf(tab.url);
  if (!origin || !/^https?:/.test(origin)) return;
  const state = await getState();
  if (state.origins.includes(origin)) {
    state.origins = state.origins.filter((o) => o !== origin);
    delete state.frameOrigins[origin];
  } else {
    state.origins.push(origin);
  }
  await chrome.storage.local.set(state);
  await syncRegistration(state);
  await chrome.tabs.reload(tab.id);          // the shim must load before the game's own scripts
}

chrome.action.onClicked.addListener(toggle);

// A frame committed: if it is an iframe inside an enabled site, cover its origin too.
chrome.webNavigation.onCommitted.addListener(async ({ tabId, frameId, url }) => {
  if (frameId === 0) return;
  const frameOrigin = originOf(url);
  if (!frameOrigin || !/^https?:/.test(frameOrigin)) return;
  let tab;
  try { tab = await chrome.tabs.get(tabId); } catch (e) { return; }
  const top = originOf(tab.url || tab.pendingUrl);
  const state = await getState();
  if (!state.origins.includes(top) || frameOrigin === top) return;
  const known = state.frameOrigins[top] || [];
  if (!known.includes(frameOrigin)) {
    state.frameOrigins[top] = [...known, frameOrigin];
    await chrome.storage.local.set(state);
    await syncRegistration(state);           // document_start from the next load on
  }
  try {                                      // and right now, for this load
    await chrome.scripting.executeScript({
      target: { tabId, frameIds: [frameId] }, files: ["frame_only.js", "inject.js"], world: "MAIN",
      injectImmediately: true,
    });
  } catch (e) { /* the frame may already be gone */ }
});

chrome.tabs.onUpdated.addListener((tabId, info, tab) => {
  if (info.status === "loading" && tab.url) showState(tabId, tab.url);
});
chrome.runtime.onStartup.addListener(async () => syncRegistration(await getState()));
chrome.runtime.onInstalled.addListener(async ({ reason }) => {
  if (reason === "install") {
    const { origins } = await chrome.storage.local.get("origins");
    if (!origins) await chrome.storage.local.set({ origins: DEFAULT_ORIGINS });
  }
  await syncRegistration(await getState());
});
