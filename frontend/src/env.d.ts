/// <reference types="vite/client" />

declare module '*.vue' {
  import type { DefineComponent } from 'vue'
  const component: DefineComponent<{}, {}, any>
  export default component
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
