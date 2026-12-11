// Config das instâncias extras (ações em 5174, câmbio em 5175).
// Mesmo app da cripto, com cache próprio para não interferir no Vite que já
// roda em 5173. Uso: VITE_INSTANCE=acoes npx vite --config vite.mercados.config.ts --port 5174
import { defineConfig, mergeConfig } from 'vite'
import base from './vite.config'

export default mergeConfig(base, defineConfig({
  cacheDir: `node_modules/.vite-${process.env.VITE_INSTANCE ?? 'mercados'}`,
}))
