// Setup tells the Quick Access panel to read the status again when it closes,
// so the panel switches to the chat without polling.
const listeners = new Set<() => void>();

/** Calls `listener` whenever setup reports a change; returns the unsubscribe. */
export function onStatusChanged(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function statusChanged() {
  listeners.forEach(listener => listener());
}
