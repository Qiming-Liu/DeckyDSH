import { callable } from "@decky/api";

/**
 * Reports what the player does in Steam to the backend's activity record
 * (py_modules/activity.py), so the agent can see what happened recently. Runs for
 * the whole Steam session, not only while the panel is open. Each Steam hook is
 * optional: one missing from this Steam version is skipped.
 */
const record = callable<[category: string, kind: string, data: Record<string, unknown>], boolean>("activity_record");

type Unregister = { unregister(): void };
// Steam's globals, typed only as far as this file uses them.
const g = globalThis as unknown as {
  SteamClient: Record<string, Record<string, (callback: (...args: any[]) => void) => Unregister>>;
  appStore?: { GetAppOverviewByAppID(appid: number): { display_name?: string } | null };
  SteamUIStore?: { WindowStore?: { GamepadUIMainWindowInstance?: MainWindow } };
};
interface MainWindow {
  m_history?: { listen(callback: (location: { pathname: string }) => void): () => void };
  BrowserWindow?: Window;
}

const DIALOG_POLL_MS = 2000;
const WINDOW_RETRY_MS = 5000;

function send(category: string, kind: string, data: Record<string, unknown> = {}) {
  void record(category, kind, data).catch(() => undefined);
}

function gameName(appid: unknown): string | undefined {
  const id = Number(appid);
  if (!id) return undefined;
  try { return g.appStore?.GetAppOverviewByAppID(id)?.display_name; } catch { return undefined; }
}

/** A small JSON-safe copy of a value whose shape this Steam version decides. */
export function plain(value: unknown, depth = 2): unknown {
  if (value === null || ["number", "boolean"].includes(typeof value)) return value;
  if (typeof value === "string") return value.slice(0, 200);
  if (typeof value !== "object" || depth <= 0 || value instanceof ArrayBuffer || ArrayBuffer.isView(value)) return undefined;
  if (Array.isArray(value)) return value.slice(0, 8).map(item => plain(item, depth - 1));
  const out: Record<string, unknown> = {};
  for (const [key, item] of Object.entries(value as Record<string, unknown>).slice(0, 16)) {
    const copy = plain(item, depth - 1);
    if (copy !== undefined) out[key] = copy;
  }
  return out;
}

function hook(area: string, name: string, callback: (...args: any[]) => void): Unregister | null {
  try {
    const register = g.SteamClient?.[area]?.[name];
    return typeof register === "function" ? register.call(g.SteamClient[area], callback) : null;
  } catch {
    return null;
  }
}

export function startActivity(): () => void {
  const stops: Array<() => void> = [];
  const started = new Map<number, number>();

  const handles = [
    hook("GameSessions", "RegisterForAppLifetimeNotifications", (event: { unAppID: number; bRunning: boolean }) => {
      const appid = event?.unAppID;
      if (event?.bRunning) {
        started.set(appid, Date.now());
        send("games", "start", { appid, name: gameName(appid) });
      } else {
        const since = started.get(appid);
        started.delete(appid);
        send("games", "exit", { appid, name: gameName(appid), seconds: since ? Math.round((Date.now() - since) / 1000) : null });
      }
    }),
    hook("Apps", "RegisterForGameActionShowError", (...args: unknown[]) => {
      const appid = args.find(arg => typeof arg === "string" && /^\d+$/.test(arg)) ?? null;
      send("games", "launch_error", { appid: appid && Number(appid), name: gameName(appid), details: plain(args) });
    }),
    hook("GameSessions", "RegisterForAchievementNotification", (data: any) => {
      const appid = data?.unAppID ?? data?.nAppID;
      send("games", "achievement", { appid, name: gameName(appid),
        achievement: data?.achievement?.strName ?? data?.achievement?.strID ?? null, details: plain(data?.achievement, 1) });
    }),
    hook("GameSessions", "RegisterForScreenshotNotification", (data: any) => {
      const appid = data?.details?.nAppID ?? data?.nAppID ?? data?.unAppID;
      send("games", "screenshot", { appid, name: gameName(appid), operation: data?.strOperation ?? null });
    }),
    hook("Downloads", "RegisterForDownloadOverview", (() => {
      let last = "";
      return (overview: any) => {
        const appid = overview?.update_appid ?? 0;
        const state = appid ? String(overview?.update_state ?? "") : "idle";
        // Steam pauses downloads while a game runs; that only matters when something downloads.
        const key = appid ? `${appid}|${state}|${overview?.paused}` : "idle";
        // Steam reports the current state on registering; "nothing downloading" then is not news.
        const first = last === "";
        if (key === last) return;
        last = key;
        if (first && state === "idle") return;
        const total = Number(overview?.update_bytes_to_download ?? 0);
        const done = Number(overview?.update_bytes_downloaded ?? 0);
        send("downloads", "download", { appid, name: gameName(appid), state, paused: !!overview?.paused,
          percent: total ? Math.round(100 * done / total) : null });
      };
    })()),
    hook("User", "RegisterForPrepareForSystemSuspendProgress", (() => {
      let last = 0;
      return () => { if (Date.now() - last > 30000) { last = Date.now(); send("system", "suspend"); } };
    })()),
    hook("User", "RegisterForResumeSuspendedGamesProgress", (() => {
      let last = 0;
      return () => { if (Date.now() - last > 30000) { last = Date.now(); send("system", "resume"); } };
    })()),
    hook("User", "RegisterForShutdownStart", () => send("system", "shutdown")),
    hook("Input", "RegisterForActiveControllerChanges", (() => {
      let last: string | null = null;
      return (...args: unknown[]) => {
        const copy = JSON.stringify(plain(args));
        // The first call is the state at registering; only changes after it are events.
        if (last !== null && copy !== last) send("system", "controllers", { details: plain(args) });
        last = copy;
      };
    })()),
  ];
  for (const handle of handles) if (handle) stops.push(() => handle.unregister());

  // The main window, its history and dialogs appear once Steam's UI is up.
  let page = "";
  let dialog = "";
  let timer = 0;
  const attach = () => {
    const main = g.SteamUIStore?.WindowStore?.GamepadUIMainWindowInstance;
    if (!main?.m_history?.listen) { timer = window.setTimeout(attach, WINDOW_RETRY_MS); return; }
    stops.push(main.m_history.listen(location => {
      if (location.pathname === page) return;
      page = location.pathname;
      const app = page.match(/\/app\/(\d+)/);
      send("steam", "page", { path: page, ...(app ? { appid: Number(app[1]), name: gameName(app[1]) } : {}) });
    }));
    const poll = window.setInterval(() => {
      const doc = main.BrowserWindow?.document;
      const text = (doc?.querySelector(".ModalOverlayContent.active") as HTMLElement | null)?.innerText?.replace(/\s+/g, " ").trim().slice(0, 300) ?? "";
      if (text !== dialog) {
        dialog = text;
        if (text) send("steam", "dialog", { text });
      }
    }, DIALOG_POLL_MS);
    stops.push(() => window.clearInterval(poll));
  };
  attach();
  stops.push(() => window.clearTimeout(timer));

  return () => { for (const stop of stops.splice(0)) { try { stop(); } catch { /* already gone */ } } };
}
