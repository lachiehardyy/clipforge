// Draws a clip's captions as transparent pictures. Started by captionfx.py:
//   node render.mjs <job.json>     {"props": {...}, "out": folder, "serve": dist folder, "concurrency": n, "browser": path or null}
//   node render.mjs --browser      fetch the browser Remotion draws with
// It runs from ClipForge's folder but its packages are in CAPTIONFX_HOME, so they are looked up there.
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {join} from 'node:path';

const need = createRequire(join(process.env.CAPTIONFX_HOME || process.cwd(), 'package.json'));
const {ensureBrowser, renderFrames, selectComposition} = need('@remotion/renderer');

if (process.argv[2] === '--browser') {
  await ensureBrowser({logLevel: 'error'});
  process.exit(0);
}
const job = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const common = {serveUrl: job.serve, inputProps: job.props, logLevel: 'error', browserExecutable: job.browser || null};
const composition = await selectComposition({...common, id: 'Captions'});
await renderFrames({
  ...common,
  composition,
  outputDir: job.out,
  imageFormat: 'png',
  concurrency: job.concurrency || 2,
  muted: true,
  onStart: () => undefined,
  onFrameUpdate: () => undefined,
});
process.exit(0);
