/* ESLint flat config: static checks without a bundler or build step. */

const browserGlobals = {
  window: "readonly",
  document: "readonly",
  URL: "readonly",
  URLSearchParams: "readonly",
  history: "readonly",
  localStorage: "readonly",
  navigator: "readonly",
  performance: "readonly",
  fetch: "readonly",
  TextDecoder: "readonly",
  AbortController: "readonly",
  HTMLElement: "readonly",
  Blob: "readonly",
  FileReader: "readonly",
  Image: "readonly",
  crypto: "readonly",
  globalThis: "readonly",
  console: "readonly",
  setTimeout: "readonly",
  clearTimeout: "readonly",
  setInterval: "readonly",
  clearInterval: "readonly",
  requestAnimationFrame: "readonly",
  cancelAnimationFrame: "readonly",
};

const nodeGlobals = {
  process: "readonly",
  Buffer: "readonly",
  console: "readonly",
  setTimeout: "readonly",
  clearTimeout: "readonly",
};

const rules = {
  "no-undef": "error",
  "no-var": "error",
  "prefer-const": "warn",
  eqeqeq: ["warn", "smart"],
  "no-unused-vars": [
    "warn",
    {
      args: "after-used",
      argsIgnorePattern: "^_",
      caughtErrors: "none",
    },
  ],
};

export default [
  {
    ignores: ["node_modules/**", "eslint.config.js"],
  },
  {
    files: ["js/**/*.js"],
    languageOptions: {
      ecmaVersion: 2023,
      sourceType: "module",
      globals: browserGlobals,
    },
    rules,
  },
  {
    files: ["tests/**/*.js"],
    languageOptions: {
      ecmaVersion: 2023,
      sourceType: "module",
      globals: nodeGlobals,
    },
    rules,
  },
];
