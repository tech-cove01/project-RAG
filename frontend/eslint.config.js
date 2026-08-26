import pluginVue from 'eslint-plugin-vue'
import tseslint from 'typescript-eslint'

export default [
  {
    ignores: ['dist/**', 'node_modules/**']
  },
  ...tseslint.configs.recommended,
  ...pluginVue.configs['flat/recommended'],
  {
    files: ['**/*.vue'],
    languageOptions: {
      parserOptions: {
        parser: tseslint.parser,
        extraFileExtensions: ['.vue']
      }
    }
  },
  {
    rules: {
      // 允许显式 any（项目与后端交互较复杂）
      '@typescript-eslint/no-explicit-any': 'off',

      // .vue 模块声明需要空对象类型
      '@typescript-eslint/no-empty-object-type': 'off',

      // v-html 用于渲染后端 Markdown，允许
      'vue/no-v-html': 'off',

      // 以下纯格式化规则交由 Prettier 处理，ESLint 不重复检查
      'vue/max-attributes-per-line': 'off',
      'vue/singleline-html-element-content-newline': 'off',
      'vue/html-self-closing': 'off',
      'vue/html-closing-bracket-spacing': 'off',
      'vue/multi-word-component-names': 'off'
    }
  }
]
