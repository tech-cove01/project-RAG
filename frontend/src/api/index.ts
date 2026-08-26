// 全局 API 配置
// 开发环境通过 Vite 代理（vite.config.ts）访问 /api，生产环境由后端同源托管
// 可通过 .env / .env.production 的 VITE_API_BASE 覆盖
export const API_BASE = import.meta.env.VITE_API_BASE || '/api'

// 允许上传的文件类型（与后端 ALLOWED_EXTENSIONS 保持一致）
export const ALLOWED_EXTENSIONS = [
  '.txt', '.md', '.markdown', '.pdf',
  '.png', '.jpg', '.jpeg', '.bmp', '.gif', '.webp'
]

// 最大上传体积 10MB
export const MAX_FILE_SIZE = 10 * 1024 * 1024

// 是否支持"深度思考"模式（模型能力开关）
// 为 true 时显示"思考"选项；为 false 时只显示"快速"
// 后端暂未接入真正的思考模型，暂与快速走同一接口，后续接入后改为 true
export const THINKING_SUPPORTED = true
