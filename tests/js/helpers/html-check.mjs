// 「画出来的 HTML 里只有自己拼的东西」的判别：按浏览器读 HTML 的方式过一遍，标签名、属性名不在名单里的都报出来。
// 给对着恶意样本渲染组件的用例用（任务管理面板、会话列表侧栏）：后端来的值（成员名、会话标题……源头是模型输出
// 与用户输入）必须当文本画；文本里少转义一个 <，值里的 <img 就成了一个新标签，属性里少转义一个引号，
// onmouseover 就成了一个新属性——两种都从标签名 / 属性名上抓。转义之后这些子串只是文字、照样在，
// 所以不能拿子串判。只依赖 Node 内置模块，不写盘、不碰界面。

const RAW = '<img src=x onerror=alert(1)>';
const QUOTE = '" onmouseover="alert(2)';
/** 样本里每个走后端来的字符串都用这一段：标签、拆属性的引号、&、闭合标签都有。 */
const EVIL = RAW + QUOTE + " & '); //</div><script>alert(3)</script>";

/** 报出 html 里不是自己拼的标签与属性。tags / attrs 是这个组件自己会用的标签名、属性名（都小写）。
 *  HTML 注释里的东西不算画出来的，整段跳过（React 的服务端渲染不出注释；真出了也不该因为注释里的字假红）。
 *  只有标签之间遇到的 <!-- 才是注释：属性值里的 <!--（在标签内部）不是——照它跳到后文第一个 --> 的话，
 *  中间的真标签就被整段吞掉了。收尾的 --> 不在就当没有注释，里面的东西照常查。 */
function check(html, tags, attrs) {
  const out = [];
  html = String(html);
  let kept = '';          // 不含注释的那一部分：「没转义的 &」只看它
  let i = 0;
  while (i < html.length) {
    const lt = html.indexOf('<', i);
    if (lt < 0) break;
    if (html.startsWith('<!--', lt)) {
      const end = html.indexOf('-->', lt + 4);
      if (end >= 0) { kept += html.slice(i, lt); i = end + 3; continue; }
    }
    if (!/[a-zA-Z/]/.test(html[lt + 1] || '')) { i = lt + 1; continue; }
    let j = lt + 1, quote = null;
    for (; j < html.length; j++) {
      const c = html[j];
      if (quote) { if (c === quote) quote = null; }
      else if (c === '"' || c === "'") quote = c;
      else if (c === '>') break;
    }
    kept += html.slice(i, Math.min(html.length, j + 1));
    if (j >= html.length) out.push('标签没收尾');
    const inner = html.slice(lt + 1, j);
    const name = (inner.match(/^\/?([a-zA-Z][a-zA-Z0-9]*)/) || [, ''])[1].toLowerCase();
    if (!tags.includes(name)) out.push('标签 ' + name);
    const rest = inner.replace(/^\/?[a-zA-Z][a-zA-Z0-9]*/, '');
    for (const m of rest.matchAll(/([a-zA-Z_:][-.a-zA-Z0-9_:.]*)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s>]*))?/g))
      if (!attrs.includes(m[1].toLowerCase())) out.push('属性 ' + m[1]);
    i = j + 1;
  }
  kept += html.slice(i);
  // React 把文本放进 HTML 时 & < > " ' 分别写成 amp lt gt quot #x27（引号在属性里也可能是 #34 / #39）
  if (/&(?!(?:amp|lt|gt|quot|#39|#x27|#x2F|#34);)/.test(kept)) out.push('没转义的 &');
  return out;
}

/** 一段文本放进 HTML 里应当写成的样子：期望值在这里自己算，不拿被测的输出当期望。 */
const asText = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
  .replace(/'/g, '&#x27;');

/** 判别自检：该放的放过，三种少转义都要报。每个用它的测试文件在自己的第一条用例里调一次。 */
function selfCheck(assert) {
  assert.deepEqual(check('<div class="a"><span title="&lt;img src=x onerror=alert(1)&gt; &amp; &quot; onmouseover=&quot;x">文本</span>'
    + '<i style="width:9%"></i><b>it&#x27;s</b></div>', ['div', 'span', 'i', 'b'], ['class', 'title', 'style']), []);
  assert.match(check('<div>' + RAW + '</div>', ['div'], ['class']).join(), /标签 img/);
  assert.match(check('<div title="" onmouseover="alert(2)">x</div>', ['div'], ['class', 'title']).join(), /属性 onmouseover/);
  assert.match(check('<div title=a onmouseover=b>x</div>', ['div'], ['class', 'title']).join(), /属性 onmouseover/);
  assert.match(check('<div>a & b</div>', ['div'], []).join(), /没转义的 &/);
  assert.match(check('<div></div><script>alert(3)</script>', ['div'], []).join(), /标签 script/);
  // 注释里的标签、属性、裸 & 都不报；注释收尾之后的东西照报
  assert.deepEqual(check('<div><!-- <img src=x onerror=alert(1)> & " onmouseover="x -->ok</div>', ['div'], []), []);
  assert.match(check('<div><!-- 注释 --><script>alert(3)</script></div>', ['div'], []).join(), /标签 script/);
  // 属性值里的 <!-- 不是注释（在标签内部）：它到后文第一个 --> 之间的东西照常查，不许整段吞掉
  assert.match(check('<div title="<!--"><img src=x onerror=1><b>-->', ['div', 'b'], ['title']).join(), /标签 img.*属性 onerror/);
  // 注释没收尾：当没有注释，里面的东西照常查
  assert.match(check('<div><!-- <script>alert(3)</script>', ['div'], []).join(), /标签 script/);
  assert.equal(asText(EVIL).includes('<'), false, '期望值里没有裸的尖括号');
}

export { EVIL, QUOTE, RAW, asText, check, selfCheck };
