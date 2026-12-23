// The strategist drawer: a chat with the FastMCP-backed /api/chat endpoint.
// Loaded on every page from base.html.

import { $, esc, postJSON } from './ui.js';

const STARTERS = [
    'Who wins 1988 under modern points?',
    'Compare Hamilton and Alonso in 2007',
    'Who won Monaco in 2021?',
    'Who won the 2008 championship under modern points?',
];

let history = [];

function drawer() { return $('#chatDrawer'); }

export function openChat(prompt) {
    const d = drawer();
    d.classList.add('open');
    d.setAttribute('aria-hidden', 'false');
    setTimeout(() => $('#chatInput').focus(), 150);
    if (prompt) send(prompt);
}

function closeChat() {
    const d = drawer();
    d.classList.remove('open');
    d.setAttribute('aria-hidden', 'true');
    document.querySelector('[data-open-chat]')?.focus();
}

function chipsHtml(prompts) {
    return `<div class="prompt-chips">${prompts.map((p) => `<button type="button" data-prompt="${esc(p)}">${esc(p)}</button>`).join('')}</div>`;
}

function welcome(text) {
    $('#chatMessages').innerHTML = `<div class="bubble bot"><p style="margin:0">${esc(text)}</p>${chipsHtml(STARTERS)}</div>`;
}

function addBubble(cls, html) {
    const box = $('#chatMessages');
    const bubble = document.createElement('div');
    bubble.className = `bubble ${cls}`;
    bubble.innerHTML = html;
    box.appendChild(bubble);
    box.scrollTop = box.scrollHeight;
    return bubble;
}

/** Just enough Markdown for the replies: headings, bold, bullets, pipe tables. Input is escaped first. */
function format(text) {
    const lines = esc(text || '').split('\n');
    const out = [];
    let table = [];
    const flush = () => {
        if (table.length >= 2) {
            const cells = (line) => line.split('|').map((s) => s.trim()).filter(Boolean);
            out.push(`<table><thead><tr>${cells(table[0]).map((h) => `<th>${h}</th>`).join('')}</tr></thead><tbody>`
                + table.slice(2).map((row) => `<tr>${cells(row).map((c) => `<td>${c}</td>`).join('')}</tr>`).join('')
                + '</tbody></table>');
        }
        table = [];
    };
    for (const raw of lines) {
        const line = raw.trim();
        if (line.startsWith('|') && line.endsWith('|')) { table.push(line); continue; }
        flush();
        out.push(line);
    }
    flush();
    return out.join('\n')
        .replace(/^#{2,3} (.*)$/gm, '<strong>$1</strong>')
        .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
        .replace(/^- (.*)$/gm, '<li>$1</li>')
        .replace(/(<li>.*<\/li>)/s, '<ul>$1</ul>')
        .replace(/\n{2,}/g, '<br><br>')
        .replace(/\n/g, '<br>');
}

async function send(message) {
    const text = message.trim();
    if (!text) return;
    addBubble('user', esc(text));
    history.push({ role: 'user', content: text });
    const typing = addBubble('bot', '<span class="typing" aria-label="Thinking"><span></span><span></span><span></span></span>');
    const sendBtn = $('#chatSend');
    sendBtn.disabled = true;
    try {
        // postJSON throws with the server's message, e.g. the AI rate limit's
        // "please wait a moment" instead of a bare "HTTP 429".
        const resp = await postJSON('/api/chat', { message: text, history });
        const data = await resp.json();
        typing.remove();
        const used = (data.tool_calls || []).map((c) => c.tool).filter(Boolean);
        const tool = used.length ? `<div class="tool-used">Used ${esc([...new Set(used)].join(', '))}</div>` : '';
        const chips = data.suggestions?.length ? chipsHtml(data.suggestions.slice(0, 3)) : '';
        // The engine's numbers (data_markdown) and the model's prose (commentary)
        // are kept apart, so it is always clear which part is computed.
        let body = `<div>${format(data.data_markdown ?? data.reply)}</div>`;
        if (data.commentary) {
            const removed = data.grounding?.removed_sentences
                ? `<div class="fine">${data.grounding.removed_sentences} sentence(s) with numbers not in the data were removed.</div>` : '';
            body += `<div class="ai-commentary"><div class="fine">Analyst commentary (AI)</div>${format(data.commentary)}${removed}</div>`;
        }
        addBubble('bot', `${tool}${body}${chips}`);
        history.push({ role: 'assistant', content: data.reply });
    } catch (err) {
        typing.remove();
        addBubble('bot error', `Couldn’t reach the strategist: ${esc(err.message)}`);
    } finally {
        sendBtn.disabled = false;
    }
}

document.addEventListener('DOMContentLoaded', () => {
    if (!drawer()) return;
    welcome('Ask me to rescore a season, compare two drivers or look up a race.');
    document.querySelectorAll('[data-open-chat]').forEach((btn) => btn.addEventListener('click', () => openChat()));
    $('#chatClose').addEventListener('click', closeChat);
    $('#chatClear').addEventListener('click', () => { history = []; welcome('Cleared. What next?'); });
    $('#chatForm').addEventListener('submit', (event) => {
        event.preventDefault();
        const input = $('#chatInput');
        const value = input.value;
        input.value = '';
        send(value);
    });
    $('#chatMessages').addEventListener('click', (event) => {
        const prompt = event.target.closest('[data-prompt]')?.dataset.prompt;
        if (prompt) send(prompt);
    });
    document.addEventListener('keydown', (event) => {
        if (event.key === 'Escape' && drawer().classList.contains('open')) closeChat();
    });
});
