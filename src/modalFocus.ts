import { ReactNode } from "react";
import { showModal } from "@decky/ui";

const CONTENT_SELECTOR = ".a8power-tab-content";
// The QAM may remount the panel while a modal is open, so retry for a short while.
const RESTORE_DELAYS_MS = [0, 50, 150, 400];

function scrollParent(el: HTMLElement | null): HTMLElement | null {
  for (let node = el?.parentElement ?? null; node; node = node.parentElement) {
    const { overflowY } = getComputedStyle(node);
    if ((overflowY === "auto" || overflowY === "scroll") && node.scrollHeight > node.clientHeight) {
      return node;
    }
  }
  return null;
}

/** Child-index path from the tab content root to `el`, to find the row again after a remount. */
function pathFromContent(el: HTMLElement | null): number[] | null {
  const root = el?.closest(CONTENT_SELECTOR);
  if (!el || !root) return null;
  const path: number[] = [];
  for (let node: Element = el; node !== root; ) {
    const parent: Element | null = node.parentElement;
    if (!parent) return null;
    path.unshift(Array.prototype.indexOf.call(parent.children, node));
    node = parent;
  }
  return path;
}

function elementAtPath(path: number[] | null): HTMLElement | null {
  let node: Element | null = path ? document.querySelector(CONTENT_SELECTOR) : null;
  for (const i of path ?? []) {
    node = node?.children[i] ?? null;
  }
  return node as HTMLElement | null;
}

/**
 * showModal that, once the modal is gone (picked, cancelled, B button), puts focus back on the
 * element that opened it and restores the scroll position of its scroll container.
 */
export function showModalKeepFocus(modal: ReactNode) {
  const opener = document.activeElement as HTMLElement | null;
  const path = pathFromContent(opener);
  const scroller = scrollParent(opener);
  const scrollTop = scroller?.scrollTop ?? 0;

  const restore = () => {
    const target = opener?.isConnected ? opener : elementAtPath(path);
    if (!target) return;
    const box = scrollParent(target);
    if (box) box.scrollTop = scrollTop;
    if (document.activeElement !== target) target.focus({ preventScroll: true });
    if (box) box.scrollTop = scrollTop;
  };

  const result = showModal(modal, undefined, {
    strTitle: "A8Power",
    bHideMainWindowForPopouts: false,
  });
  result.ClosedPromise.then(() => {
    for (const delay of RESTORE_DELAYS_MS) {
      setTimeout(() => requestAnimationFrame(restore), delay);
    }
  });
  return result;
}
