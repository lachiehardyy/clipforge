// Builds dist/ from src/. Run after changing anything in src/: npm install && npm run build, then commit dist/.
import {bundle} from '@remotion/bundler';
import {readdirSync, rmSync, writeFileSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
rmSync(join(here, 'dist'), {recursive: true, force: true});
await bundle({entryPoint: join(here, 'src', 'index.jsx'), outDir: join(here, 'dist'), enableCaching: false, publicDir: null});
// Remotion also puts its editor in there (45 MB). Drawing only needs the page, its script and the fonts.
for (const f of readdirSync(join(here, 'dist'))) {
  if (!['index.html', 'bundle.js'].includes(f) && !f.endsWith('.ttf')) rmSync(join(here, 'dist', f), {recursive: true});
}
// It wants a source map to be there (only used to explain errors), but not a real one.
writeFileSync(join(here, 'dist', 'bundle.js.map'), '{"version":3,"sources":[],"names":[],"mappings":""}\n');
console.log('Built dist/');
