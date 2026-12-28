/**
 * Bundles what tools/nommage runs in Node (scripts/natif.ts and scripts/nommage-traits.ts) into plain JavaScript: it starts in 0.2 s instead
 * of the 2 to 3 s vite-node takes to read the same sources. Called by tools/nommage/paquet.py, not by hand:
 *   node scripts/paquet-nommage.mjs <folder>
 */
import { build } from 'vite';

const outDir = process.argv[2];
if (!outDir) {
  console.error('usage: paquet-nommage <folder>');
  process.exit(2);
}
await build({
  configFile: false,
  publicDir: false,
  logLevel: 'warn',
  ssr: { noExternal: true },
  build: {
    ssr: true,
    outDir,
    emptyOutDir: true,
    minify: false,
    rollupOptions: {
      input: { natif: 'scripts/natif.ts', traits: 'scripts/nommage-traits.ts' },
      output: { entryFileNames: '[name].mjs', chunkFileNames: '[name].mjs' },
    },
  },
});
