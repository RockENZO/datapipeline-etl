const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const template = fs.readFileSync(path.join(__dirname, '../web_map/templates/index.html'), 'utf8');
const searchStart = template.indexOf('// Search function');
const searchEnd = template.indexOf("toggleAllBtn.addEventListener('click'", searchStart);
assert.ok(searchStart >= 0 && searchEnd > searchStart);

const requests = [];
const clicks = {};
const markers = [];
const stats = { textContent: '' };
const loading = { style: {} };
const searchInput = { value: '', addEventListener() {} };
const context = {
    AbortController, URLSearchParams, encodeURIComponent, console,
    map: { getBounds: () => ({ getWest: () => 150, getSouth: () => -34, getEast: () => 152, getNorth: () => -33 }) },
    datasetSelector: { value: 'stairs' }, datasetConfigs: { stairs: {} },
    searchInput, stats, loading, datasetCounts: { stairs: 0 },
    datasetLayers: { stairs: { clearLayers() { markers.length = 0; }, addLayer(marker) { markers.push(marker.title); } } },
    createMarker: feature => ({ title: feature.title, bindPopup() {} }), createPopupContent() {},
    searchBtn: { addEventListener(_, handler) { clicks.search = handler; } },
    clearBtn: { addEventListener(_, handler) { clicks.clear = handler; } },
    updateLegend() {},
    fetch(url, options) {
        return new Promise(resolve => requests.push({
            url, signal: options?.signal,
            respond(title) {
                resolve({ ok: true, json: async () => ({ success: true, data: { features: [{ title }] }, dataset: {} }) });
            },
        }));
    },
};
vm.runInNewContext(template.slice(searchStart, searchEnd), context);

async function run() {
    searchInput.value = 'old';
    const old = clicks.search();
    searchInput.value = 'current';
    const current = clicks.search();
    assert.match(requests[0].url, /query=old/);
    assert.match(requests[1].url, /query=current/);

    // Emulate a response delivered anyway, including an already queued completion.
    requests[0].respond('stale');
    await old;
    assert.deepEqual(markers, []);
    assert.equal(loading.style.display, 'block');
    assert.equal(requests[0].signal.aborted, true);

    requests[1].respond('current');
    await current;
    assert.deepEqual(markers, ['current']);
    assert.match(stats.textContent, /current/);
    assert.equal(loading.style.display, 'none');

    const clearing = clicks.search();
    clicks.clear();
    requests[2].respond('cleared');
    await clearing;
    assert.equal(requests[2].signal.aborted, true);
    assert.deepEqual(markers, []);
    assert.equal(stats.textContent, 'Ready to search');
    assert.equal(loading.style.display, 'none');
}

run().catch(error => {
    console.error(error);
    process.exitCode = 1;
});
