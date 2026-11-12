import js from '@eslint/js'
import tseslint from 'typescript-eslint'
import pluginVue from 'eslint-plugin-vue'

export default [{ ignores: ['dist/**', 'node_modules/**'] }, js.configs.recommended, ...tseslint.configs.recommended, ...pluginVue.configs['flat/recommended'], { files: ['**/*.vue'], languageOptions: { parserOptions: { parser: tseslint.parser } } }, { files: ['**/*.{ts,vue}'], languageOptions: { globals: { window: 'readonly', document: 'readonly', fetch: 'readonly', alert: 'readonly', FormData: 'readonly', File: 'readonly', Response: 'readonly', HTMLDivElement: 'readonly', HTMLInputElement: 'readonly', Event: 'readonly' } } }]
