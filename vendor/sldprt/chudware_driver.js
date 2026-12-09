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
 * still written and "provenance_error" says why.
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

try {
  main(process.argv.slice(2));
} catch (e) {
  emit({ ok: false, error: String(e && e.message || e) }, 1);
}
