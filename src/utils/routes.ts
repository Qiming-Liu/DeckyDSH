import { Navigation } from "@decky/ui";

export const SETUP_ROUTE = "/decky-dsh/setup";
export const SETTINGS_ROUTE = "/decky-dsh/settings";

let startOver = false;

/** Opens setup at its first step (the key), not at the first unfinished one. */
export function openSetupFromStart() {
  startOver = true;
  Navigation.Navigate(SETUP_ROUTE);
}

/** Read once by the setup page as it opens. */
export function takeSetupStartOver() {
  const value = startOver;
  startOver = false;
  return value;
}

let keyProvider: string | null = null;

/** Opens setup's key step with a provider already picked, to add or replace its key. */
export function openSetupForProvider(provider: string) {
  keyProvider = provider;
  openSetupFromStart();
}

/** Read once by the key step as it opens; null keeps the provider in use. */
export function takeSetupProvider() {
  const value = keyProvider;
  keyProvider = null;
  return value;
}

let settingsPage: string | null = null;

/** Opens Settings at one of its pages, by the page's identifier. */
export function openSettingsAt(page: string) {
  settingsPage = page;
  Navigation.Navigate(SETTINGS_ROUTE);
  Navigation.CloseSideMenus();
}

/** Read once by Settings as it opens; null opens the first page. */
export function takeSettingsPage() {
  const value = settingsPage;
  settingsPage = null;
  return value;
}
