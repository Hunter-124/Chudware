'use strict';
/* Chudware driver for the vendored sldprt converter (MIT, Chudware; not part of upstream).
 *
 *   <js runtime> chudware_driver.js <input> <out.step> [--provenance <out.json>]
 *
 * Writes the exact native Parasolid body of a SolidWorks part (.sldprt, SolidWorks 2011 OLE2 and
 * 2015+ containers) or a Parasolid transmit file (.x_t text, .x_b neutral binary) as AP214 STEP in
 * millimetres, then prints one JSON line on stdout:
 *
 *   {"ok":true, "step":..., "format":"sldprt"|"x_t"|"x_b", "report":{...}, "saved":{...}}
 *   {"ok":false, "error":"..."}
 *
 * With --provenance, a SolidWorks part also gets <out.json>: the feature provenance of every face
 * of its body (chudware_provenance.js) and the swXmlContents/KeyWords feature list, and the result
 * line names it as "provenance". Provenance is informative: when it cannot be read the STEP is
 * still written and "provenance_error" says why. Its "local_bodies" lists the bodies of the
 * part's Imported features (Config-N-FeatureBodies/LocalBodies) in file order: "in_part" says the
 * finished body still holds it; one a later feature used up (cut, filleted) carries its own exact
 * body as "step", since the finished body no longer shows it.
 *
 * The exit code is 0 only when the STEP was written. Upstream code under src/ is used unmodified
 * (see SLDPRT_ARTIFACT.lock); runs under Node 18+ or Bun (omp with BUN_BE_BUN=1).
 */
const fs = require('fs');
const path = require('path');

function emit(obj, code) {
  process.stdout.write(JSON.stringify(obj) + '\n');
  process.exitCode = code;
}

function main(argv) {
  const [input, output] = argv;
  const pi = argv.indexOf('--provenance');
  const provOut = pi > 1 ? argv[pi + 1] : null;
  if (!input || !output || (pi > 1 && !provOut))
    return emit({ ok: false, error: 'usage: chudware_driver.js <input> <out.step> [--provenance <out.json>]' }, 2);
  let provenance = null, provenanceError = null;
  const ext = path.extname(input).toLowerCase();
  const bytes = fs.readFileSync(input);
  let text, report, saved = null, format;
  if (ext === '.x_t' || ext === '.x_b') {
    format = ext.slice(1);
    const xt = require('./src/parasolid/xt');
    const stepExport = require('./src/step/export');
    const parsed = xt.parse(bytes, ext === '.x_b');
    if (parsed.error) throw Error('Parasolid ' + format + ' not fully read: ' + parsed.error);
    ({ text, report } = stepExport.toSTEP(parsed, {}));
  } else if (ext === '.sldprt') {
    format = 'sldprt';
    const sldprt = require('./src/index');
    ({ text, report } = sldprt.toSTEP(bytes, { mode: 'exact' }));
    if (provOut) {
      try {
        const prov = require('./chudware_provenance');
        const p = prov.provenance(sldprt.readBrep(bytes).parsed);
        p.keywords = keywords(sldprt, bytes);
        p.local_bodies = localBodies(bytes);
        fs.writeFileSync(provOut, JSON.stringify(p));
        provenance = provOut;
      } catch (e) { provenanceError = String(e && e.message || e); }
    }
    try {
      const info = sldprt.info(bytes);
      const h = (info.saved && info.saved.history) || [];
      const created = h.find(e => e.created) || null;
      saved = {
        version: info.saved ? info.saved.version : null,
        release: info.saved ? info.saved.release : null,
        created: created ? created.release : null,
        container: info.container,
      };
    } catch (_) { /* provenance is informative only */ }
  } else {
    return emit({ ok: false, error: 'unsupported extension ' + ext + ' (expected .sldprt, .x_t or .x_b)' }, 2);
  }
  fs.writeFileSync(output, text);
  const res = { ok: true, step: output, format, report, saved };
  if (provenance) res.provenance = provenance;
  if (provenanceError) res.provenance_error = provenanceError;
  emit(res, 0);
}

// The swXmlContents/KeyWords stream (UTF-8 XML, SolidWorks 2015+): every FeatureManager node
// with its id, name, type and driving dimensions. Raw text; the reader parses it.
function keywords(sldprt, bytes) {
  const modern = sldprt.container.modern;
  if (modern.isOLE2(bytes)) return null;
  const st = modern.decompressOpenSX(bytes, sldprt.inflateRaw, sldprt.inflateZlib);
  const k = st['swXmlContents/KeyWords'];
  return k ? Buffer.from(k).toString('utf8') : null;
}

// Each section of the active configuration's LocalBodies stream that is a solid body:
// {in_part, step}. in_part is false when its BODY_IN_LIGHTWEIGHT_PERM attribute is 0.
function localBodies(bytes) {
  const partition = require('./src/parasolid/partition');
  const xt = require('./src/parasolid/xt');
  const stepExport = require('./src/step/export');
  const all = partition.streams(bytes);
  if (!Object.keys(all).some(k => /(?:^|\/)Config-\d+-Partition$/.test(k))) return [];
  const primary = partition.extractPrimary(bytes, all);
  const b = all[primary.name.replace(/^(?:Contents\/)?(Config-\d+)-Partition$/, '$1-FeatureBodies/LocalBodies')];
  if (!b) return [];
  const buf = Buffer.from(b.buffer, b.byteOffset, b.length), guid = Buffer.from(partition.GUID);
  const out = [];
  for (let g = buf.indexOf(guid); g >= 4; g = buf.indexOf(guid, g + 1)) {
    const end = g + buf.readUInt32LE(g - 4);
    if (end > b.length) continue;
    const w = partition.sections(b.subarray(0, end), g - 4);
    if (w.error || w.out.length !== 1) continue;
    const q = xt.parse(w.out[0].body, true);
    if (q.error || !q.nodes.some(n => n.type === 14)) continue;
    const inPart = !inPartFlags(q).includes(0);
    out.push({ in_part: inPart, step: inPart ? null : stepExport.toSTEP(q, {}).text });
  }
  return out;
}

// BODY_IN_LIGHTWEIGHT_PERM attribute values of a parsed section's bodies.
function inPartFlags(q) {
  const by = new Map(q.nodes.map(n => [n.index, n])), out = [];
  const name = d => {
    const n = by.get(d) && by.get(by.get(d).values.identifier);
    if (!n) return '';
    const v = n.values.string;
    return Array.isArray(v) ? v.join('') : v;
  };
  for (const a of q.nodes) {
    if (a.type !== 81 || (by.get(a.values.owner) || {}).type !== 12
        || name(a.values.definition) !== 'BODY_IN_LIGHTWEIGHT_PERM') continue;
    const v = (a.values.fields || []).map(i => by.get(i)).find(n => n && n.type === 82);
    if (v) out.push(v.values.values[0]);
  }
  return out;
}

try {
  main(process.argv.slice(2));
} catch (e) {
  emit({ ok: false, error: String(e && e.message || e) }, 1);
}
