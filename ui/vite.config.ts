import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// O build (ui/dist) é servido pelo backend local do app e embutido no Geppetto.exe.
// Em desenvolvimento: `python -m geppetto_app --ui-url http://localhost:5173` + `npm run dev`
// (a interface fala direto com o backend pela origem passada em ?backend=).
export default defineConfig({
  plugins: [react()],
  base: './',
  build: { chunkSizeWarningLimit: 1500 },
})
