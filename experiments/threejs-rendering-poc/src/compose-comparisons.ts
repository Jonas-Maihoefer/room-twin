import { chromium } from 'playwright';
import { mkdir, readFile } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';

const args = process.argv.slice(2);
const arg = (key: string) => {
  const index = args.indexOf(key);
  return index < 0 ? '' : args[index + 1];
};
const out = resolve(arg('--out') || 'comparison.png');
const inputs = [
  ['Original capture', arg('--original')],
  ['Blender preview', arg('--blender')],
  ['Three.js textured', arg('--textured')],
  ['Three.js neutral', arg('--neutral')],
] as const;
if (inputs.some(([, path]) => !path)) throw new Error('Provide --original --blender --textured --neutral and --out');

const panels = await Promise.all(inputs.map(async ([label, inputPath]) => {
  const path = resolve(inputPath);
  const mime = path.toLowerCase().endsWith('.jpg') || path.toLowerCase().endsWith('.jpeg') ? 'image/jpeg' : 'image/png';
  const data = (await readFile(path)).toString('base64');
  return `<section><h2>${label}</h2><img src="data:${mime};base64,${data}"></section>`;
}));
const html = `<!doctype html><meta charset="utf-8"><style>
*{box-sizing:border-box}body{margin:0;background:#f4f6f8;color:#243341;font:16px system-ui,sans-serif}
main{display:grid;grid-template-columns:repeat(4,480px);gap:8px;padding:8px}section{overflow:hidden}h2{height:40px;margin:0;padding:8px 10px;font-size:16px}img{display:block;width:480px;height:640px;object-fit:fill;background:#d9dde1}
</style><main>${panels.join('')}</main>`;
const browser = await chromium.launch({ headless: true, args: ['--use-angle=swiftshader'] });
try {
  const page = await browser.newPage({ viewport: { width: 1952, height: 660 }, deviceScaleFactor: 1 });
  await page.setContent(html, { waitUntil: 'load' });
  await page.screenshot({ path: out, fullPage: true });
  console.log(JSON.stringify({ out, panels: inputs.map(([label, path]) => ({ label, path: resolve(path) })) }));
} finally {
  await browser.close();
}
