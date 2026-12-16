import { build } from 'esbuild'
import { copyFile, mkdir, readFile, writeFile } from 'node:fs/promises'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

process.chdir(dirname(fileURLToPath(import.meta.url)))
const out = resolve('../../src/takefork/_ui')
await mkdir(out, { recursive: true })
await build({
  bundle: true,
  minify: true,
  legalComments: 'none',
  define: { 'process.env.NODE_ENV': '"production"' },
  entryPoints: ['src/app.tsx'],
  outfile: out + '/app.js',
  target: ['es2020'],
  jsx: 'automatic',
  format: 'iife',
  charset: 'utf8',
  logLevel: 'info',
})
for (const file of ['index.html', 'fork.svg', 'app.css']) await copyFile('src/' + file, out + '/' + file)
await copyFile(
  'node_modules/@fontsource-variable/inter/files/inter-latin-wght-normal.woff2',
  out + '/sans.woff2'
)
await copyFile(
  'node_modules/@fontsource/dm-mono/files/dm-mono-latin-400-normal.woff2',
  out + '/mono.woff2'
)
const notices = []
for (const dep of [
  'react',
  'react-dom',
  'scheduler',
  'lucide-react',
  '@fontsource-variable/inter',
  '@fontsource/dm-mono',
]) {
  const base = 'node_modules/' + dep + '/'
  const version = JSON.parse(await readFile(base + 'package.json', 'utf8')).version
  notices.push(dep + ' ' + version + '\n' + (await readFile(base + 'LICENSE', 'utf8')))
}
await writeFile(out + '/THIRD_PARTY.txt', notices.join('\n\n'))
