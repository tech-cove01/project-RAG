import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// Vite 配置
// - 开发环境：通过代理将 /api 转发到后端 FastAPI（默认 9900），避免跨域
// - 生产环境：vite build 输出到 dist，由后端 FastAPI 挂载
export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url))
    }
  },
  server: {
    port: 5173,
    proxy: {
      // 开发时把 /api 请求代理到后端，解决 CORS
      '/api': {
        target: 'http://127.0.0.1:9900',
        changeOrigin: true
      }
    }
  },
  build: {
    outDir: 'dist',
    assetsDir: 'assets',
    rollupOptions: {
      output: {
        // 手动分包：把不常变的第三方库拆成独立 chunk，便于浏览器长期缓存
        manualChunks: {
          'vue-vendor': ['vue', 'vue-router', 'pinia'],
          'markdown-vendor': ['marked', 'highlight.js/lib/core']
        }
      }
    }
  }
})
