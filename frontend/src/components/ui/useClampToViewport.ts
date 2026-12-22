import { useLayoutEffect, type RefObject } from "react";

/** Gap kept between a popup and the edge of the screen. */
const VIEWPORT_MARGIN = 8;

/** Shifts an absolutely positioned popup sideways (via margin-left) so it stays
 * on screen when its trigger sits near the left or right edge, as on a phone. */
export function useClampToViewport(ref: RefObject<HTMLElement | null>, open: boolean) {
  useLayoutEffect(() => {
    const el = ref.current;
    if (!open || !el) return;
    el.style.marginLeft = "0px";
    const rect = el.getBoundingClientRect();
    const overLeft = VIEWPORT_MARGIN - rect.left;
    const overRight = rect.right - (window.innerWidth - VIEWPORT_MARGIN);
    if (overLeft > 0) el.style.marginLeft = `${overLeft}px`;
    else if (overRight > 0) el.style.marginLeft = `${-overRight}px`;
  }, [ref, open]);
}
