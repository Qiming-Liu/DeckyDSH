// A reply notification asks the chat panel to show the chat it is about. The panel
// may not be mounted yet (Quick Access closed) or may only be hidden (in a game),
// so the wish is kept until taken and also announced to a mounted panel.
let wanted: string | null = null;
const listeners = new Set<() => void>();

export function wantChat(id: string) {
  wanted = id;
  listeners.forEach(listener => listener());
}

/** The chat to show, once; null when none was asked for. */
export function takeWantedChat() {
  const id = wanted;
  wanted = null;
  return id;
}

/** Calls `listener` when a chat is asked for; returns the unsubscribe. */
export function onWantedChat(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
