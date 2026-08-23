import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      name: 'chat',
      component: () => import('@/views/ChatView.vue'),
      meta: { title: '智能助手工作台' }
    },
    {
      path: '/aiops',
      name: 'aiops',
      component: () => import('@/views/AIOpsView.vue'),
      meta: { title: '智能运维诊断' }
    },
    {
      path: '/demo',
      name: 'demo',
      component: () => import('@/views/DemoView.vue'),
      meta: { title: '链路演示' }
    },
    {
      path: '/graph',
      name: 'graph',
      component: () => import('@/views/GraphView.vue'),
      meta: { title: '运维知识图谱' }
    }
  ]
})

router.afterEach((to) => {
  const title = to.meta.title as string | undefined
  document.title = title ? `${title} · 企业智能助手` : '企业智能助手'
})

export default router
