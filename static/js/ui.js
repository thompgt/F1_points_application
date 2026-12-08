// Small DOM and formatting helpers shared by every view.

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

/** Escape text before it goes into innerHTML. Every dataset string passes through here. */
export function esc(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

/** Points without a trailing ".0", keeping genuine halves (1950s shared drives, half-points races). */
export function pts(value) {
    if (value === null || value === undefined) return '—';
    const n = Number(value);
    return Number.isInteger(n) ? String(n) : n.toFixed(1);
}

export function signed(value) {
    const n = Number(value);
    if (n > 0) return `+${pts(n)}`;
    if (n < 0) return `−${pts(-n)}`;
    return '0';
}

/**
 * Places gained against the real result. `real` is where the driver actually
 * finished, `now` where they finish when recalculated.
 */
export function movement(real, now) {
    if (real === null || real === undefined) return { text: '—', cls: 'same', label: 'no real result' };
    const gained = real - now;
    if (gained > 0) return { text: `▲ ${gained}`, cls: 'up', label: `up ${gained}` };
    if (gained < 0) return { text: `▼ ${-gained}`, cls: 'down', label: `down ${-gained}` };
    return { text: '—', cls: 'same', label: 'no change' };
}

export function toast(message, type = 'info') {
    const box = document.getElementById('toasts');
    if (!box) return;
    const item = document.createElement('div');
    item.className = `toast ${type}`;
    item.textContent = message;
    box.appendChild(item);
    setTimeout(() => item.remove(), type === 'danger' ? 8000 : 5000);
}

export function show(el, visible) {
    if (el) el.hidden = !visible;
}

export function loadingHtml(text) {
    return `<div class="loading"><span class="spinner" aria-hidden="true"></span>${esc(text)}</div>`;
}

export async function getJSON(url) {
    const resp = await fetch(url);
    if (!resp.ok) throw new Error(await errorText(resp));
    return resp.json();
}

export async function postJSON(url, body) {
    const resp = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    });
    if (!resp.ok) throw new Error(await errorText(resp));
    return resp;
}

async function errorText(resp) {
    try {
        const data = await resp.json();
        if (typeof data.detail === 'string') return data.detail;
    } catch { /* not JSON */ }
    return `Request failed (${resp.status})`;
}
