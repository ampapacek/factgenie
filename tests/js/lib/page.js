// A rendered FactGenie page in jsdom, with its own scripts run in page order,
// so that tests reach the real markup and the handlers the page binds.
// The pages are rendered by the Python test that runs the node test (see
// tests/test_form_pages_js.py) and passed as files.
const fs = require('fs');
const path = require('path');
const { JSDOM, VirtualConsole } = require('jsdom');
const { readStatic } = require('./env');

// Libraries that need a real browser (layout, canvas) are replaced by stubs.
const STUBBED = ['lib/popper.min.js', 'lib/bootstrap.min.js', 'lib/huebee.min.js'];

const STUBS = `
window.bootstrap = {
    Modal: class { constructor(el) { this.el = el; } show() { $(this.el).addClass('show'); } hide() { $(this.el).removeClass('show'); } },
    Tooltip: class { constructor(el) { this.el = el; } },
    Tab: { getOrCreateInstance: () => ({ show() {} }) },
    Collapse: { getOrCreateInstance: (el) => ({ show() { $(el).addClass('show'); $(\`[href="#\${el.id}"]\`).attr('aria-expanded', 'true'); } }) },
};
window.Huebee = class {
    constructor(element) { this.element = element; }
    setColor(color) { this.element.style.backgroundColor = color; }
};
window.SimpleMDE = class {
    constructor(options) { this.text = ''; }
    value(text) { if (text === undefined) return this.text; this.text = text ?? ''; }
};
$.fn.modal = function () { return this; };
$.fn.tooltip = function () { return this; };
`;

// `setup(window)` runs after jQuery and the stubs, before the page scripts
// (e.g. to stub the server routes).
function loadPage(file, setup = null) {
    // the <script> tags are run below, in one piece; 'dangerously' only lets the
    // inline handlers of the markup (onclick="...") run
    const html = fs.readFileSync(file, 'utf8').replace(/<script\b/g, '<script type="text/x-page-script"');
    const virtualConsole = new VirtualConsole();
    const errors = [];
    // an error in an inline handler is reported here, not thrown
    virtualConsole.on('jsdomError', (error) => errors.push(error.message));
    const dom = new JSDOM(html, { runScripts: 'dangerously', virtualConsole });
    const { window } = dom;
    window.__errors = errors;
    window.__warnings = [];
    window.console.warn = (...args) => window.__warnings.push(args);
    window.alert = (text) => { window.__alerts.push(text); };
    window.__alerts = [];
    window.confirm = () => true;
    window.scrollTo = () => {};
    window.HTMLElement.prototype.scrollIntoView = function () { window.__scrolledTo = this; };

    const parts = [];
    let jqueryDone = false;
    for (const script of window.document.querySelectorAll('script')) {
        const src = script.getAttribute('src');
        if (!src) {
            parts.push(script.textContent);
            continue;
        }
        const match = src.match(/\/static\/js\/(.+)$/);
        if (!match) {
            continue;  // an external library (SimpleMDE): stubbed
        }
        if (match[1] === 'lib/jquery.min.js') {
            window.eval(readStatic(match[1]));
            window.eval(STUBS);
            if (setup) setup(window);
            jqueryDone = true;
            continue;
        }
        if (STUBBED.includes(match[1])) {
            continue;
        }
        parts.push(readStatic(match[1]));
    }
    if (!jqueryDone) {
        throw new Error(`${path.basename(file)}: the page loads no jQuery`);
    }
    // one script, so that the top-level declarations are shared as between <script> tags
    // `window.lexical("annotations")` reads a top-level let/const of the page scripts
    parts.push('window.lexical = (name) => eval(name);');
    window.eval(parts.join('\n;\n'));
    return window;
}

function tick(ms = 0) {
    return new Promise(resolve => setTimeout(resolve, ms));
}

module.exports = { loadPage, tick };
