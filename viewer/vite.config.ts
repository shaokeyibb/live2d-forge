import { cpSync } from 'node:fs';
import { resolve } from 'node:path';
import { defineConfig } from 'vite';

const framework = resolve(__dirname, '../vendor/CubismWebFramework');
const outDir = process.env.FORGE_VIEWER_OUT ?? resolve(__dirname, '../src/live2d_forge/_viewer');

// Built into the Python package, which serves it (live2d_forge/webserver.py) together with local model files and
// the Cubism Core. There is no dev server: the package rebuilds the page when these sources change.
export default defineConfig({
  base: './',
  plugins: [{ name: 'cubism-shaders', closeBundle: () => cpSync(resolve(framework, 'Shaders/WebGL'), resolve(outDir, 'shaders'), { recursive: true }) }],
  resolve: { alias: { '@framework': resolve(framework, 'src') } },
  build: { outDir, emptyOutDir: true, target: 'es2022' },
});
