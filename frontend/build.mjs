import { build } from 'esbuild';
import { readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('..', import.meta.url));
process.chdir(root);
const license = async path => (await readFile(path, 'utf8')).replace(/\r\n/g, '\n');
const notices = '@supabase/auth-js 2.121.0\n\n' +
  await license('frontend/node_modules/@supabase/auth-js/LICENSE') +
  '\n\ntslib 2.8.1\n' + await license('frontend/node_modules/tslib/LICENSE.txt') +
  '\n\ntslib 2.8.1\n' + await license('frontend/node_modules/tslib/CopyrightNotice.txt');
await writeFile('src/testatlas/web/assets/account-LICENSE.txt', notices);
await build({
  absWorkingDir: root,
  entryPoints: ['frontend/account.js'],
  outfile: 'src/testatlas/web/assets/account.js',
  bundle: true,
  minify: true,
  format: 'iife',
  target: 'es2022',
  supported: {'template-literal': false},
  legalComments: 'inline',
  banner: {js: '/*!\n' + notices.replace(/\*\//g, '* /') + '\n*/'},
});
await build({
  absWorkingDir: root,
  entryPoints: ['frontend/oauth-callback.js'],
  outfile: 'src/testatlas/web/assets/oauth-callback.js',
  bundle: true,
  minify: true,
  format: 'iife',
  target: 'es2022',
});
