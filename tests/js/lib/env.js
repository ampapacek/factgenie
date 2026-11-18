// Shared helpers for the node tests: a jsdom window with jQuery and the
// FactGenie scripts, evaluated like consecutive <script> tags.
const fs = require('fs');
const path = require('path');
const { JSDOM, VirtualConsole } = require('jsdom');

const REPO_ROOT = path.resolve(__dirname, '..', '..', '..');
const STATIC_JS = path.join(REPO_ROOT, 'factgenie', 'static', 'js');

// The scripts of the annotation page, in page order, without the page script.
const SCRIPTS = ['lib/mdast-gfm.bundle.js', 'output-renderers.js', 'citations.js', 'span-reasons.js', 'span-annotator.js', 'output-view.js'];

function readStatic(relPath) {
    return fs.readFileSync(path.join(STATIC_JS, relPath), 'utf8');
}

// A window with jQuery and the given scripts evaluated as one script, so
// they share top-level declarations. The listed globals become window
// properties. `setup(window)` runs before the scripts (to set the globals they read). Console output of the scripts is collected in window.__warnings.
function createWindow(scripts = SCRIPTS, expose = ['SpanAnnotator'], setup = null) {
    const dom = new JSDOM('<!DOCTYPE html><html><body></body></html>', {
        runScripts: 'outside-only',
        virtualConsole: new VirtualConsole(),
    });
    const { window } = dom;
    window.eval(readStatic('lib/jquery.min.js'));
    window.__warnings = [];
    if (setup) setup(window);
    window.console.warn = (...args) => window.__warnings.push(args);
    const exposeCode = expose.map(name => `window.${name} = ${name};`).join('\n');
    window.eval(`${scripts.map(readStatic).join('\n;\n')}\n;${exposeCode}`);
    return window;
}

// A tiny test runner: test(name, fn), then finish() prints and exits.
function runner() {
    const failures = [];
    let passed = 0;
    return {
        test(name, fn) {
            try {
                fn();
                passed += 1;
            } catch (err) {
                failures.push(`${name}: ${err.message}`);
            }
        },
        finish() {
            console.log(`passed: ${passed}, failed: ${failures.length}`);
            failures.forEach(failure => console.log(`FAIL ${failure}`));
            process.exit(failures.length === 0 ? 0 : 1);
        },
    };
}

function assertEqual(actual, expected, what = 'value') {
    const a = JSON.stringify(actual);
    const e = JSON.stringify(expected);
    if (a !== e) {
        throw new Error(`${what}: expected ${e}, got ${a}`);
    }
}

module.exports = { REPO_ROOT, SCRIPTS, readStatic, createWindow, runner, assertEqual };
