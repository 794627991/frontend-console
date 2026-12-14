// ask-md.js 的替身里「找顶层块」的那一段（流出中的正文按块稳定要用，见 web/js/harness/flow/mdstream.js）：
// mdBlockStarts 取真身的源码——怎么取实例、怎么归一化围栏、怎么找块都是它的事，替身里不另抄一份。
// 用它的替身里要有 _harnessMdInstance 与 _hgNormalizeFences（真的 base.js，或者从 base.js 切出来的那一段），
// 以及 window.markdownit（vendor 里那份 Markdown-it）。不画流出中正文的测试给空的就行，不用这一段。
import fs from 'node:fs';
import path from 'node:path';
import { projectRoot } from './load-web.mjs';

const ask = fs.readFileSync(path.join(projectRoot, 'web/js/harness/ask-md.js'), 'utf8').replace(/\r\n/g, '\n');
const at = ask.indexOf('  function mdBlockStarts(text) {');
const end = ask.indexOf('\n  }\n', at);
if (at < 0 || end < at) throw new Error('ask-md.js 里找不到 mdBlockStarts');
export const MD_BLOCK_STARTS = "import { blockStarts } from './flow/mdstream.js';\nexport " + ask.slice(at + 2, end + 4) + '\n';
