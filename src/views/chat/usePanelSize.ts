import { RefObject, useLayoutEffect, useState } from "react";

// Room left under the panel so Steam's own bottom edge never hides the composer.
const BOTTOM_GAP = 6;

/**
 * The height that makes the panel fill the Quick Access window below Decky's title,
 * so only the messages scroll, and how far to pull it down over Decky's bottom padding.
 * The menu mounts while it is still sliding in, before the window has its final size,
 * so the height is checked again until it settles.
 */
export function usePanelSize(root: RefObject<HTMLElement | null>) {
  const [height, setHeight] = useState<number | null>(null);
  const [pull, setPull] = useState(0);

  useLayoutEffect(() => {
    // The panel renders into the Quick Access window, not the window this code runs in.
    const measure = () => {
      const element = root.current;
      const view = element?.ownerDocument.defaultView;
      if (!element || !view) return;
      // Decky keeps some space under every panel; whatever still makes its
      // scroller scroll comes off the panel, so focus changes never shift it.
      let scroller = element.parentElement;
      while (scroller && view.getComputedStyle(scroller).overflowY !== "auto") scroller = scroller.parentElement;
      const overflow = scroller ? Math.max(0, scroller.scrollHeight - scroller.clientHeight) : 0;
      if (scroller) scroller.scrollTop = 0;
      if (overflow > 0) setPull(previous => Math.min(previous + overflow, 160));
      const next = Math.round(view.innerHeight - element.getBoundingClientRect().top - BOTTOM_GAP);
      if (next > 200) setHeight(previous => previous === next ? previous : next);
    };
    measure();
    const timer = setInterval(measure, 500);
    return () => clearInterval(timer);
  }, []);

  return { height, pull };
}
