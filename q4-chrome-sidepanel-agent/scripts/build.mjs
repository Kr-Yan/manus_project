import { build } from 'esbuild';
import { cp, mkdir, rm } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, '..');
const distDir = path.join(rootDir, 'dist');

async function runBuild() {
  await rm(distDir, { recursive: true, force: true });
  await mkdir(distDir, { recursive: true });

  const common = {
    bundle: true,
    sourcemap: false,
    target: 'chrome120',
    logLevel: 'info',
  };

  await Promise.all([
    build({
      ...common,
      entryPoints: [path.join(rootDir, 'src/background/index.ts')],
      outfile: path.join(distDir, 'background.js'),
      format: 'esm',
    }),
    build({
      ...common,
      entryPoints: [path.join(rootDir, 'src/content/index.ts')],
      outfile: path.join(distDir, 'content.js'),
      format: 'iife',
    }),
    build({
      ...common,
      entryPoints: [path.join(rootDir, 'src/sidepanel/main.ts')],
      outfile: path.join(distDir, 'sidepanel.js'),
      format: 'iife',
    }),
  ]);

  await cp(path.join(rootDir, 'public/manifest.json'), path.join(distDir, 'manifest.json'));
  await cp(path.join(rootDir, 'public/icons'), path.join(distDir, 'icons'), { recursive: true });
  await cp(path.join(rootDir, 'src/sidepanel/index.html'), path.join(distDir, 'sidepanel.html'));
  await cp(path.join(rootDir, 'src/sidepanel/styles.css'), path.join(distDir, 'styles.css'));

  console.log('[build] MV3 extension built cleanly to dist/');
}

runBuild().catch((err) => {
  console.error('[build] Failed:', err);
  process.exit(1);
});
