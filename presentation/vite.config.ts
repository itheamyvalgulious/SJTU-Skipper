import { fileURLToPath, URL } from 'node:url';
import { defineConfig } from 'vite';

// 演示网页构建配置。
// - base './'：产物可用任意静态服务器（含子路径）打开；
// - 所有依赖本地打包，禁止运行时 CDN（教室可能离线）；
// - 模块调试页放在 presentation/dev/ 下，Vite dev 直接访问 /dev/<name>.html。
export default defineConfig({
  base: './',
  server: {
    host: '127.0.0.1',
    port: 5180,
    strictPort: true,
  },
  preview: {
    host: '127.0.0.1',
    port: 5181,
    strictPort: true,
  },
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  build: {
    target: 'es2022',
    outDir: 'dist',
    assetsDir: 'assets',
    chunkSizeWarningLimit: 4096,
  },
});
