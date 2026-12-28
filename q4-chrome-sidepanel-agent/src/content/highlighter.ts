import { OVERLAY_ATTR } from './dom-snapshot';

const BOX_ID = 'sidepilot-highlight-box';
const PILL_ID = 'sidepilot-highlight-pill';
const STYLE_ID = 'sidepilot-highlight-style';

let activeTarget: HTMLElement | null = null;
let repositionBound = false;

function ensureStyle(): void {
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.setAttribute(OVERLAY_ATTR, 'true');
  style.textContent = `
    @keyframes sidepilot-pulse {
      0% { box-shadow: 0 0 0 0 rgba(37, 99, 235, 0.42); }
      70% { box-shadow: 0 0 0 7px rgba(37, 99, 235, 0); }
      100% { box-shadow: 0 0 0 0 rgba(37, 99, 235, 0); }
    }
    #${BOX_ID} {
      position: fixed;
      z-index: 2147483646;
      pointer-events: none;
      border: 2px solid #2563EB;
      border-radius: 6px;
      background: rgba(37, 99, 235, 0.08);
      animation: sidepilot-pulse 1.5s infinite;
      transition: top 120ms ease, left 120ms ease, width 120ms ease, height 120ms ease;
      box-sizing: border-box;
    }
    #${PILL_ID} {
      position: fixed;
      z-index: 2147483647;
      pointer-events: none;
      background: #2563EB;
      color: #FFFFFF;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 11px;
      font-weight: 600;
      line-height: 1.25;
      padding: 3px 8px;
      border-radius: 999px;
      box-shadow: 0 2px 8px rgba(15, 23, 42, 0.22);
      max-width: 260px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
  `;
  (document.head || document.documentElement).appendChild(style);
}

function updatePosition(): void {
  if (!activeTarget || !document.contains(activeTarget)) {
    clearHighlight();
    return;
  }
  const box = document.getElementById(BOX_ID);
  const pill = document.getElementById(PILL_ID);
  if (!box || !pill) return;

  const rect = activeTarget.getBoundingClientRect();
  const pad = 3;
  const top = Math.max(2, rect.top - pad);
  const left = Math.max(2, rect.left - pad);
  const width = Math.max(12, rect.width + pad * 2);
  const height = Math.max(12, rect.height + pad * 2);

  box.style.top = `${top}px`;
  box.style.left = `${left}px`;
  box.style.width = `${width}px`;
  box.style.height = `${height}px`;

  const pillTop = top >= 28 ? top - 24 : Math.min(window.innerHeight - 26, top + height + 6);
  const pillLeft = Math.min(Math.max(4, left), Math.max(4, window.innerWidth - 264));
  pill.style.top = `${pillTop}px`;
  pill.style.left = `${pillLeft}px`;
}

export function highlightElement(el: HTMLElement, stepNumber: number, label: string): void {
  ensureStyle();
  activeTarget = el;

  // Bring into comfortable view before placing highlight
  const rect = el.getBoundingClientRect();
  const vh = window.innerHeight || document.documentElement.clientHeight || 800;
  if (rect.top < 40 || rect.bottom > vh - 40) {
    el.scrollIntoView({ behavior: 'instant', block: 'center', inline: 'nearest' });
  }

  let box = document.getElementById(BOX_ID);
  if (!box) {
    box = document.createElement('div');
    box.id = BOX_ID;
    box.setAttribute(OVERLAY_ATTR, 'true');
    box.setAttribute('data-chrome-agent-highlight', 'true');
    document.documentElement.appendChild(box);
  }

  let pill = document.getElementById(PILL_ID);
  if (!pill) {
    pill = document.createElement('div');
    pill.id = PILL_ID;
    pill.setAttribute(OVERLAY_ATTR, 'true');
    document.documentElement.appendChild(pill);
  }

  pill.textContent = `#${stepNumber} · ${label}`;
  updatePosition();

  if (!repositionBound) {
    window.addEventListener('scroll', updatePosition, { passive: true, capture: true });
    window.addEventListener('resize', updatePosition, { passive: true });
    window.addEventListener('beforeunload', clearHighlight, { once: true });
    repositionBound = true;
  }
}

export function clearHighlight(): void {
  activeTarget = null;
  document.getElementById(BOX_ID)?.remove();
  document.getElementById(PILL_ID)?.remove();
  document.getElementById(STYLE_ID)?.remove();
  if (repositionBound) {
    window.removeEventListener('scroll', updatePosition, true);
    window.removeEventListener('resize', updatePosition);
    repositionBound = false;
  }
}
