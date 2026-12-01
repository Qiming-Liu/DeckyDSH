import { addEventListener, removeEventListener, routerHook, toaster } from "@decky/api";
import { definePlugin, Navigation, QuickAccessTab } from "@decky/ui";
import { useEffect, useState } from "react";
import { startActivity } from "./utils/activity";
import { getStatus } from "./utils/backend";
import { getLanguage, initLanguage, PLUGIN_NAME, translate } from "./utils/i18n";
import { wantChat } from "./utils/openChat";
import { panelVisible } from "./utils/panel";
import { SETTINGS_ROUTE, SETUP_ROUTE } from "./utils/routes";
import { SettingsPage } from "./views/Pages";
import Panel from "./views/Panel";
import SetupPage from "./views/SetupPage";
import { PluginGlyph } from "./views/icons";

/** The Quick Access title: the plugin's name and, on the right, its version. */
function Title() {
  const [version, setVersion] = useState("");
  useEffect(() => { void getStatus().then(status => setVersion(status.plugin_version)).catch(() => undefined); }, []);
  return <div style={{ flex: "1 1 auto", minWidth: 0, display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
    <span>{PLUGIN_NAME}</span>
    {version && <span style={{ padding: "0 8px", border: "1px solid rgba(255,255,255,.14)", borderRadius: 10, fontFamily: "ui-monospace, Menlo, Consolas, monospace", fontSize: 12, fontWeight: 400, color: "#8b929a" }}>v{version}</span>}
  </div>;
}

/** dsh waits for an approval; with the panel closed nobody would see it otherwise. */
function onPermission(title: string, what: string) {
  if (panelVisible()) return;
  const locale = getLanguage();
  toaster.toast({ title: translate(locale, "approvalToastTitle"), body: [title, what].filter(Boolean).join(" · ") || PLUGIN_NAME, critical: true });
}

/** A reply finished (sent only when the player turned the notification on). */
function onReply(title: string, text: string, failed: boolean, chat?: string) {
  if (panelVisible()) return;
  const locale = getLanguage();
  toaster.toast({
    title: title || PLUGIN_NAME, body: failed ? translate(locale, "replyFailed") : text || translate(locale, "replyDone"),
    // Pressing the notification opens the panel on the chat that answered.
    onClick: () => {
      if (chat) wantChat(chat);
      Navigation.OpenQuickAccessMenu(QuickAccessTab.Decky);
    },
  });
}

export default definePlugin(() => {
  void initLanguage();
  routerHook.addRoute(SETUP_ROUTE, SetupPage, { exact: true });
  // Not exact: each Settings page has its own route under this one.
  routerHook.addRoute(SETTINGS_ROUTE, SettingsPage, { exact: false });
  const stopActivity = startActivity();
  const replyListener = addEventListener<[string, string, boolean, string]>("chat_reply", onReply);
  const permissionListener = addEventListener<[string, string]>("chat_permission", onPermission);

  return {
    name: PLUGIN_NAME,
    titleView: <Title />,
    content: <Panel />,
    icon: <PluginGlyph />,
    onDismount() {
      stopActivity();
      removeEventListener("chat_reply", replyListener);
      removeEventListener("chat_permission", permissionListener);
      routerHook.removeRoute(SETUP_ROUTE);
      routerHook.removeRoute(SETTINGS_ROUTE);
    },
  };
});
