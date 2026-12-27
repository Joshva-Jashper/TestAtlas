import { build } from 'esbuild';
import { readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
const root = fileURLToPath(new URL('..', import.meta.url));
process.chdir(root);
await build({absWorkingDir: root, entryPoints: ['frontend/account.js'], outfile: 'src/testatlas/web/assets/account.js',
  bundle: true, minify: true, format: 'iife', target: 'es2022', legalComments: 'inline'});
const license = (await readFile('frontend/node_modules/@supabase/auth-js/LICENSE', 'utf8')).replace(/\r\n/g, '\n');
await writeFile('src/testatlas/web/assets/account-LICENSE.txt', '@supabase/auth-js 2.121.0\n\n' + license);

for (const name of ['LICENSE.txt', 'CopyrightNotice.txt']) {
  const text = (await readFile('frontend/node_modules/tslib/' + name, 'utf8')).replace(/\r\n/g, '\n');
  await writeFile('src/testatlas/web/assets/account-LICENSE.txt', await readFile('src/testatlas/web/assets/account-LICENSE.txt', 'utf8') + '\n\ntslib 2.8.1\n' + text);
}
