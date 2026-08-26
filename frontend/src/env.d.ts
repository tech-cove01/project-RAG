/// <reference types="vite/client" />

declare module '*.vue' {
  import type { DefineComponent } from 'vue'
  const component: DefineComponent<{}, {}, any>
  export default component
}

// Vite 环境变量类型声明（自定义 VITE_ 前缀变量）
interface ImportMetaEnv {
  readonly VITE_API_BASE: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

// vis-network 通过 CDN 全局加载（见 index.html），声明全局命名空间
declare global {
  interface Window {
    vis: {
      Network: new (...args: any[]) => any
      DataSet: new (...args: any[]) => any
    }
  }
}

export {}
