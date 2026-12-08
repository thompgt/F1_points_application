// Plotly rendering in the page's dark theme.
//
// The server sends figures with team colours on the traces but a light
// layout (the PDF report draws the same figures on white). Here the layout is
// swapped for the dark one; trace colours are left as the server set them.

const FONT = 'Titillium Web, system-ui, sans-serif';
const MONO = 'JetBrains Mono, monospace';

const AXIS = {
    gridcolor: '#22252B',
    zerolinecolor: '#33373F',
    linecolor: '#33373F',
    tickfont: { family: MONO, size: 11, color: '#9CA3AF' },
    title: { font: { family: FONT, size: 12, color: '#9CA3AF' } },
    automargin: true,
};

function themed(layout, { height, legend = true } = {}) {
    const out = { ...layout };
    delete out.template;
    delete out.title;
    delete out.coloraxis;
    return {
        ...out,
        height: height ?? out.height,
        paper_bgcolor: 'rgba(0,0,0,0)',
        plot_bgcolor: 'rgba(0,0,0,0)',
        font: { family: FONT, size: 12, color: '#C4C8CF' },
        margin: { l: 48, r: 16, t: 12, b: 40 },
        xaxis: { ...(out.xaxis || {}), ...AXIS, title: { ...AXIS.title, text: out.xaxis?.title?.text ?? out.xaxis?.title ?? '' } },
        yaxis: { ...(out.yaxis || {}), ...AXIS, title: { ...AXIS.title, text: out.yaxis?.title?.text ?? out.yaxis?.title ?? '' } },
        showlegend: legend,
        legend: { orientation: 'h', x: 0, y: -0.18, font: { family: FONT, size: 12, color: '#C4C8CF' }, bgcolor: 'rgba(0,0,0,0)' },
        hovermode: 'x unified',
        hoverlabel: { bgcolor: '#1B1D23', bordercolor: '#33373F', font: { family: MONO, size: 12, color: '#FFFFFF' } },
    };
}

function slimTraces(traces) {
    return traces.map((t) => ({
        ...t,
        line: { width: 2.5, ...(t.line || {}) },
        marker: { size: 5, ...(t.marker || {}) },
    }));
}

const CONFIG = { responsive: true, displaylogo: false, modeBarButtonsToRemove: ['lasso2d', 'select2d'] };

/** Draw a server-built figure (JSON string or object) into `elementId`. */
export function renderFigure(elementId, figure, options = {}) {
    const el = document.getElementById(elementId);
    if (!el || !figure || typeof Plotly === 'undefined') return null;
    const fig = typeof figure === 'string' ? JSON.parse(figure) : figure;
    const data = slimTraces(fig.data || []);
    const layout = themed(fig.layout || {}, options);
    Plotly.react(el, data, layout, CONFIG);
    return { el, data, layout };
}

/**
 * Re-draw a line chart round by round. Returns a stop function. The axes are
 * fixed to the full season first so the lines grow into the frame instead of
 * the frame rescaling every step.
 */
export function replay(drawn, { stepMs = 350, onDone } = {}) {
    const { el, data, layout } = drawn;
    const maxX = Math.max(...data.flatMap((t) => t.x || [0]));
    const rounds = maxX;
    const maxY = Math.max(...data.flatMap((t) => t.y || [0]));
    const fixed = {
        ...layout,
        xaxis: { ...layout.xaxis, range: [0.5, maxX + 0.5], autorange: false },
        yaxis: { ...layout.yaxis, range: [0, maxY * 1.05], autorange: false },
    };
    let step = 1;
    let timer = null;
    const draw = () => {
        // Filter by round number, not index: a driver who missed a race has a
        // shorter series, and slicing by index would push them ahead in time.
        const partial = data.map((t) => {
            const keep = (t.x || []).map((x, i) => (x <= step ? i : -1)).filter((i) => i >= 0);
            return { ...t, x: keep.map((i) => t.x[i]), y: keep.map((i) => t.y[i]) };
        });
        Plotly.react(el, partial, fixed, CONFIG);
        step += 1;
        if (step > rounds) {
            clearInterval(timer);
            Plotly.react(el, data, layout, CONFIG);
            onDone?.();
        }
    };
    draw();
    timer = setInterval(draw, stepMs);
    return () => {
        clearInterval(timer);
        Plotly.react(el, data, layout, CONFIG);
    };
}

/** Resize every chart inside a container, for charts drawn while it was hidden. */
export function resizeWithin(container) {
    if (typeof Plotly === 'undefined') return;
    container.querySelectorAll('.js-plotly-plot').forEach((el) => Plotly.Plots.resize(el));
}
