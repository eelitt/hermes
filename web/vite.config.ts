import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), ['VITE_HERMES_UI_TOKEN', 'HERMES_UI_PORT'])
  const token = env.VITE_HERMES_UI_TOKEN
  return {
    envPrefix: 'PUBLIC_',
    server: {
      host: '127.0.0.1',
      strictPort: true,
      proxy: {
        '^/(?:runs|watchlist|observability|evaluations)(?:/|$)': {
          target: `http://127.0.0.1:${env.HERMES_UI_PORT || 8765}`,
          changeOrigin: true,
          headers: token ? { Authorization: `Bearer ${token}` } : {},
        },
      },
    },
  }
})
