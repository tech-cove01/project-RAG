// 全局 API 配置
// 开发环境通过 Vite 代理（vite.config.ts）访问 /api，生产环境由后端同源托管
export const API_BASE = '/api'

// 允许上传的文件类型（与后端 ALLOWED_EXTENSIONS 保持一致）
export const ALLOWED_EXTENSIONS = [
  '.txt', '.md', '.markdown', '.pdf',
  '.png', '.jpg', '.jpeg', '.bmp', '.gif', '.webp'
]

// 最大上传体积 10MB
export const MAX_FILE_SIZE = 10 * 1024 * 1024
