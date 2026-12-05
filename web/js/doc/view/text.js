// ============================================================
// docview / text —— 文本归一化与 UTF-16 安全截断
//
// 译自 ZCode 的 OR/src/domain/text.ts（文档 5.4 的清单）。三个使用场景：
//   1. 段落文本对齐（docx 的 p:N 靠文本前缀匹配到渲染元素，见 4.2.1）
//   2. read_document 的回传截断（后端按字节预算切，前端这里按 UTF-16 安全切）
//   3. 查找与高亮：两边必须用同一套归一化，否则中文全角空格/兼容字符对不上
//
// **代理对（surrogate pair）是硬性要求**：emoji 与部分生僻汉字在两个 UTF-16
// 码元里，截断切在中间会产出孤立代理项——JSON.stringify 出来是 \udXXX，
// Python json.loads 接受但它不是合法 Unicode 标量值，回传前端再渲染就是乱码
// （AC-3.12 专门验这一条）。
// ============================================================

/** 归一化：把所有空白（含换行）压成单个空格、去首尾。查找与对齐都用它。 */
export function normalize(s) {
  return String(s == null ? '' : s)
    .replace(/[\s 　]+/g, ' ')   // \s 已含 \r\n\t；另补不换行空格与全角空格
    .trim();
}

/** 只压空白的版本：保留换行（表格单元格文本靠换行拼接，见 4.2.1 的 t:N）。 */
export function normalizeKeepLines(s) {
  return String(s == null ? '' : s)
    .replace(/\r\n?/g, '\n')
    .replace(/[ 　\t]/g, ' ')
    .split('\n').map(l => l.replace(/ {2,}/g, ' ').trim()).join('\n')
    .trim();
}

/** 归一化后转小写——对齐时用，中文不受影响，英文标题大小写不该挡匹配。 */
export function foldText(s) {
  return normalize(s).toLowerCase();
}

/**
 * UTF-16 安全截断：不切开代理对。
 * @param {string} s
 * @param {number} n 最多保留多少个 UTF-16 码元
 */
export function truncate(s, n) {
  const t = String(s == null ? '' : s);
  const lim = Math.max(0, n | 0);
  if (t.length <= lim) return t;
  let cut = lim;
  // 切点前一个是高位代理（0xD800-0xDBFF）= 切在代理对中间，退一格
  const code = t.charCodeAt(cut - 1);
  if (code >= 0xd800 && code <= 0xdbff) cut -= 1;
  return t.slice(0, cut);
}

/** 按码点计数（给需要「字符数」而不是「码元数」的界面用）。 */
export function codePointLength(s) {
  let n = 0;
  const t = String(s == null ? '' : s);
  for (let i = 0; i < t.length; i += 1) {
    const c = t.charCodeAt(i);
    if (c >= 0xd800 && c <= 0xdbff && i + 1 < t.length) {
      const d = t.charCodeAt(i + 1);
      if (d >= 0xdc00 && d <= 0xdfff) i += 1;
    }
    n += 1;
  }
  return n;
}

/**
 * 字节 → 文本（文本类渲染器用：md / txt / json 面板拿到的是原始字节）。
 *
 * 先看 BOM，认四种：UTF-8、UTF-16 LE / BE（Windows 上 PowerShell 5.1 的 `>` 重定向、记事本
 * 存的「Unicode」都是它）、UTF-32 LE / BE（PowerShell 的 `-Encoding UTF32`）。UTF-16
 * 必须先认：`FF FE` 开头的字节按下面的顺序会落进 GBK 分支，解出来是夹着 NUL 的乱码。
 * 不带 BOM 的 UTF-16 认不出，按下面的顺序解。
 *
 * 没有 BOM：先按 UTF-8 **严格**解——AI 写的文件都是 UTF-8，解得开就是它；解不开再按
 * GBK **严格**解（中文 Windows 上记事本旧版存的 txt 就是这个编码，硬按 UTF-8 解是满屏
 * 乱码；GBK 的中文字节几乎必然违反 UTF-8 的续字节规则，所以不会认错方向）；再不行用
 * UTF-8 宽松解，坏字节变替换符，至少能看。
 *
 * **前两步都必须是严格的**：TextDecoder 默认不严格，坏字节悄悄变成替换符而不抛异常——
 * 那第三步永远走不到，上面那句「至少能看」就是空的。
 */

/** UTF-16 BE：字节对调后按 LE 解（只依赖 'utf-16le' 这一种编码；尾巴上孤立的半个码元丢掉）。 */
function utf16be(view) {
  const out = new Uint8Array(view.length & ~1);
  for (let i = 0; i < out.length; i += 2) {
    out[i] = view[i + 1];
    out[i + 1] = view[i];
  }
  return new TextDecoder('utf-16le').decode(out);
}

/** UTF-32：每 4 字节一个码点，自己拆（TextDecoder 没有这种编码）。代理区与超出 U+10FFFF
 *  的按解码器的惯例给替换符；尾巴上不足 4 字节的丢掉。 */
function utf32(view, start, littleEndian) {
  let out = '';
  for (let i = start; i + 4 <= view.length; i += 4) {
    const cp = (littleEndian
      ? (view[i] | view[i + 1] << 8 | view[i + 2] << 16 | view[i + 3] << 24)
      : (view[i] << 24 | view[i + 1] << 16 | view[i + 2] << 8 | view[i + 3])) >>> 0;
    out += (cp > 0x10ffff || (cp >= 0xd800 && cp <= 0xdfff)) ? '\uFFFD' : String.fromCodePoint(cp);
  }
  return out;
}

export function decodeBytes(bytes) {
  const view = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  const n = view.length;
  if (n >= 4 && view[0] === 0xff && view[1] === 0xfe && view[2] === 0 && view[3] === 0) {
    return utf32(view, 4, true);                       // UTF-32 LE
  }
  if (n >= 4 && view[0] === 0 && view[1] === 0 && view[2] === 0xfe && view[3] === 0xff) {
    return utf32(view, 4, false);                      // UTF-32 BE
  }
  if (n >= 2 && view[0] === 0xff && view[1] === 0xfe) {
    return new TextDecoder('utf-16le').decode(view.subarray(2));
  }
  if (n >= 2 && view[0] === 0xfe && view[1] === 0xff) {
    return utf16be(view.subarray(2));
  }
  let text = '';
  try {
    text = new TextDecoder('utf-8', { fatal: true }).decode(view);
  } catch (_) {
    try {
      text = new TextDecoder('gbk', { fatal: true }).decode(view);
    } catch (__) {
      text = new TextDecoder('utf-8').decode(view);
    }
  }
  return text.replace(/^\uFEFF/, '');
}

/**
 * 读文件的请求被拒时，把后端写在响应体里的原因取出来给用户看（「文本文件超过 8MB 上限，
 * 请用编辑器打开」「转换失败（需要安装 Word…）」）。响应不是 JSON 或没带说明时给空串，
 * 调用方退回状态码。
 * @param {Response} resp
 */
export async function httpErrorText(resp) {
  try {
    const j = await resp.json();
    return j && j.err ? String(j.err) : '';
  } catch (_) {
    return '';
  }
}
