import { build } from 'esbuild'
import { readFileSync, readdirSync, writeFileSync } from 'node:fs'

const outdir = '../coi_blueprint/web'
const { metafile } = await build({
  entryPoints: { app: 'src/main.tsx' },
  outdir,
  bundle: true,
  minify: true,
  metafile: true,
  legalComments: 'none',
  target: 'es2022',
  charset: 'utf8',
  logLevel: 'info',
})

// 只随离线页面分发实际打包的依赖许可。
const packages = new Set(['node_modules/tailwindcss'])
for (const output of Object.values(metafile.outputs)) {
  for (const file of Object.keys(output.inputs)) {
    const root = file.match(/^node_modules\/(?:@[^/]+\/)?[^/]+/)
    if (root) packages.add(root[0])
  }
}
const read = file => readFileSync(file, 'utf8').trim()
const notices = [read('NOTICE.txt'), read('LICENSE')]
for (const root of [...packages].sort()) {
  const { name, version } = JSON.parse(read(root + '/package.json'))
  const license = readdirSync(root).find(file => /^license(\.md|\.txt)?$/i.test(file))
  if (!license) throw new Error('缺少许可证 ' + name)
  notices.push(name + ' ' + version + '\n' + read(root + '/' + license))
}
writeFileSync(outdir + '/NOTICE.txt', notices.join('\n\n') + '\n')
