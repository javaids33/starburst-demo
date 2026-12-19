module.exports = {
  root: true,
  env: { browser: true, es2022: true },
  parser: '@typescript-eslint/parser',
  parserOptions: { ecmaVersion: 'latest', sourceType: 'module', ecmaFeatures: { jsx: true } },
  plugins: ['@typescript-eslint', 'react-hooks'],
  extends: ['eslint:recommended', 'plugin:@typescript-eslint/recommended', 'plugin:react-hooks/recommended'],
  ignorePatterns: ['dist', 'node_modules'],
  rules: {
    '@typescript-eslint/no-explicit-any': 'warn',
    '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_', varsIgnorePattern: '^_' }],
  },
  overrides: [
    {
      // A feature may not import another feature; cross-feature only via shell/extensions and HTTP.
      // Files directly in src/features/<id>/ reach a sibling feature via '../<other>'.
      files: ['src/features/*/*.{ts,tsx}'],
      rules: { 'no-restricted-syntax': ['error', ...crossFeature(1)] },
    },
    {
      // Files one level deeper reach a sibling feature via '../../<other>'; '../../../shell' is fine.
      files: ['src/features/*/*/**/*.{ts,tsx}'],
      rules: { 'no-restricted-syntax': ['error', ...crossFeature(2)] },
    },
  ],
};

// esquery regexes cannot contain '/' or '[' (hence \x2F): match '../' x depth followed by a name
// character other than '.', which is "another feature's directory" for that depth.
function crossFeature(depth) {
  const message = 'Features must not import other features. Use shell/extensions or HTTP.';
  const up = '\\.\\.\\x2F'.repeat(depth);
  const re = `/^${up}\\w/`;
  return [
    { selector: `ImportDeclaration[source.value=${re}]`, message },
    { selector: `ImportExpression[source.value=${re}]`, message },
  ];
}
