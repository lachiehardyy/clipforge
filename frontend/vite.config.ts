import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

// The built dashboard is committed to ../static/dist so installed copies need no Node.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  base: '/static/dist/',
  build: { outDir: '../static/dist', emptyOutDir: true, chunkSizeWarningLimit: 900 },
  server: { proxy: { '/api': 'http://localhost:8765', '/media': 'http://localhost:8765', '/oauth': 'http://localhost:8765', '/ws': { target: 'ws://localhost:8765', ws: true } } },
});
